import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { expect, it, vi } from "vitest";
import { capture, repo } from "./policy-repo.ts";

it("applies working-tree policy immediately and surfaces semantic weakenings as non-blocking notices", () => {
  const dir = repo("[ts]\nmax_file_loc=50");
  fs.writeFileSync(
    path.join(dir, "slop-guard.toml"),
    '[ts]\nmax_file_loc=100\ndisabled_rules=["no-any-outside-shims"]',
  );
  fs.writeFileSync(path.join(dir, "src/a.ts"), "export const a:any=1;");
  const run = capture();
  const result = run(["check", dir, "--base", "HEAD", "--json"]);
  expect(result.code).toBe(0);
  expect(result.json).toMatchObject({
    policy_source: "worktree",
    violation_count: 0,
    policy_weakenings: expect.arrayContaining([
      "max_file_loc raised 50 -> 100",
      "disabled_rules expanded: no-any-outside-shims",
    ]),
  });

  const text = run(["check", dir, "--base", "HEAD"]);
  expect(text.code).toBe(0);
  expect(text.stdout).toContain("Notice  Policy weakened");
});

it("handles first adoption without approval and checks required_version immediately", () => {
  const dir = repo("[python]");
  const run = capture();
  const args = ["check", dir, "--base", "HEAD", "--json"];
  expect(run(args)).toMatchObject({ code: 0, json: { policy_source: "worktree" } });
  fs.writeFileSync(
    path.join(dir, "slop-guard.toml"),
    '[ts]\nrequired_version=">=0.2.0"\nmax_function_loc=1',
  );
  expect(run(args)).toMatchObject({ code: 0, json: { policy_weakenings: [] } });
  fs.writeFileSync(path.join(dir, "slop-guard.toml"), '[ts]\nrequired_version="<0.2.0"');
  expect(run(args).stdout).toContain("engine-version-mismatch");
});

it("fails cleanly on invalid working-tree policy or waivers", () => {
  const dir = repo("[ts]");
  fs.writeFileSync(path.join(dir, "slop-guard.toml"), "broken");
  expect(capture()(["check", dir, "--base", "HEAD", "--json"]).code).toBe(2);
  fs.writeFileSync(path.join(dir, "slop-guard.toml"), "[ts]");
  fs.writeFileSync(path.join(dir, "waivers.toml"), "broken");
  expect(capture()(["check", dir, "--base", "HEAD", "--json"]).code).toBe(2);
});

it("rejects invalid dispatch, removed flags, extra positionals, and gives command-specific help", () => {
  const run = capture();
  for (const name of ["constructor", "toString", "__proto__", "approve"]) {
    expect(run([name]).code).toBe(2);
    expect(run(["explain", name, "--json"]).code).toBe(2);
  }
  for (const command of ["check", "init", "doctor", "explain"]) {
    expect(run([command, ".", "extra"]).code).toBe(2);
    for (const flag of ["--help", "-h"]) {
      expect(run([command, flag])).toMatchObject({
        code: 0,
        stdout: expect.stringContaining("Usage: slop-guard-ts " + command),
      });
    }
  }
  expect(run(["check", "--base="]).code).toBe(2);
  expect(run(["--policy-ref", "HEAD"]).stderr).toContain("--policy-ref was removed");
  expect(run(["check", "--policy-ref=HEAD"])).toMatchObject({
    code: 2,
    stderr: expect.stringContaining("--policy-ref was removed"),
  });
  expect(run(["check", "--allow-config-changes"])).toMatchObject({
    code: 2,
    stderr: expect.stringContaining("--allow-config-changes was removed"),
  });
  expect(run(["check", "--protect-configs"])).toMatchObject({
    code: 2,
    stderr: expect.stringContaining("--protect-configs was removed"),
  });
});

it("grandfathers existing debt and applies working-tree waivers immediately", () => {
  const root = repo();
  const run = capture();
  const args = ["check", root, "--base", "HEAD", "--json"];
  fs.writeFileSync(path.join(root, "src/a.ts"), "export const a = 1;\nexport const b = 2;");
  execFileSync(
    "git",
    ["-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qam", "legacy"],
    { cwd: root },
  );
  fs.writeFileSync(path.join(root, "slop-guard.toml"), "[ts]\nmax_file_loc=1");
  expect(run(args).json).toMatchObject({
    ok: true,
    grandfathered_count: 1,
    policy_source: "worktree",
  });
  fs.writeFileSync(
    path.join(root, "waivers.toml"),
    '[[waiver]]\nrule="max-file-loc"\npath="src/a.ts"\nreason="migration"\nexpires="2099-01-01"',
  );
  expect(run(args).json).toMatchObject({
    waived_count: 1,
    grandfathered_count: 0,
  });
});

it.each([
  ["conflicting-lockfiles", "npm-shrinkwrap.json"],
  ["no-dynamic-eval-outside-shims", "createRequire"],
  ["no-ambient-escape-outside-shims", "module-local"],
  ["no-unapproved-test-skip", "JUnit XML"],
] as const)("explains the boundaries of %s", (rule, text) => {
  expect(capture()(["explain", rule])).toMatchObject({
    code: 0,
    stdout: expect.stringContaining(text),
  });
});

it("rejects duplicate base flags with a usage error", () => {
  const root = repo();
  expect(capture()(["check", root, "--base", "HEAD", "--base=HEAD"])).toMatchObject({
    code: 2,
    stderr: expect.stringContaining("--base"),
  });
});

it.each(["slop-guard.toml", "waivers.toml", "pnpm-lock.yaml"])(
  "refuses to read linked %s",
  (file) => {
    const root = repo();
    const outside = repo();
    const target = path.join(outside, "external");
    fs.writeFileSync(
      target,
      file === "pnpm-lock.yaml" ? "lockfileVersion: '9.0'\nimporters: { .: {} }" : "",
    );
    const link = path.join(root, file);
    fs.symlinkSync(target, link);
    const run = capture();
    const symlinkError = { code: 2, stderr: expect.stringMatching(/symlink/i) };
    expect(run(["check", root])).toMatchObject(symlinkError);
    expect(run(["check", root, "--base", "HEAD"])).toMatchObject(symlinkError);
  },
);

it("identifies enclosing policy for member directories without local slop-guard.toml", () => {
  const root = repo("[ts]");
  const member = path.join(root, "packages/a");
  fs.mkdirSync(path.join(member, "src"), { recursive: true });
  fs.writeFileSync(path.join(member, "src/a.ts"), "export {};");
  const run = capture();
  for (const flags of [[], ["--base", "HEAD"]])
    expect(run(["check", member, ...flags])).toMatchObject({
      code: 2,
      stderr: expect.stringContaining(root),
    });
});

it("batches snapshot reads across unicode, newline paths and embedded newlines", () => {
  const root = repo();
  for (let i = 0; i < 40; i++)
    fs.writeFileSync(
      path.join(root, "src", String(i) + "é\nfile.ts"),
      'export const x:any="🌻";\n',
    );
  execFileSync("git", ["add", "."], { cwd: root });
  execFileSync(
    "git",
    ["-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "inputs"],
    { cwd: root },
  );
  const trace = path.join(root, "trace");
  vi.stubEnv("GIT_TRACE", trace);
  try {
    expect(capture()(["check", root, "--base", "HEAD", "--json"]).json).toMatchObject({
      grandfathered_count: 40,
      ok: true,
    });
    const log = fs.readFileSync(trace, "utf8");
    expect(log).toContain("cat-file --batch");
    expect(log.match(/show-prefix/g)?.length ?? 0).toBeLessThan(20);
  } finally {
    vi.unstubAllEnvs();
  }
});
