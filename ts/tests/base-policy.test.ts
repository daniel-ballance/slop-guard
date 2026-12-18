import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { expect, it, vi } from "vitest";
import { repo, capture, recordApproval } from "./policy-repo.ts";

const switches = Array.from({ length: 32 }, (_, i) => ({
  basePolicy: Boolean(i & 16),
  headPolicy: Boolean(i & 8),
  base: Boolean(i & 4),
  protect: Boolean(i & 2),
  allow: Boolean(i & 1),
}));
it.each(switches)("selects policy for %o", ({ basePolicy, headPolicy, base, protect, allow }) => {
  const dir = repo(basePolicy ? "[ts]\nmax_file_loc=50" : undefined);
  const policy = path.join(dir, "slop-guard.toml");
  if (headPolicy)
    fs.writeFileSync(policy, '[ts]\nprotected_paths=[]\ndisabled_rules=["no-any-outside-shims"]');
  else fs.rmSync(policy, { force: true });
  fs.writeFileSync(path.join(dir, "src/a.ts"), "export const a:any=1;");
  const args = ["check", dir, "--json"];
  if (base) args.push("--base", "HEAD");
  if (protect) args.push("--protect-configs");
  if (allow) recordApproval(dir);
  const result = capture()(args);
  const invalid = !base && protect;
  const sha = expect.stringMatching(/^[a-f0-9]{40}$/);
  const different = basePolicy || headPolicy;
  const paths = [
    ...(different ? ["slop-guard.toml"] : []),
    ...(!basePolicy && headPolicy ? ["src/"] : []),
  ];
  const approved = base && allow && different;
  const blocked = base && different && !allow;
  const explicitAny = !headPolicy || (base && !approved);
  expect(result.code).toBe(invalid ? 2 : blocked || explicitAny ? 1 : 0);
  if (invalid) return;
  expect(result.json).toMatchObject({
    policy_source: !base ? "worktree" : approved ? "head" : "base",
    policy_sha: base && !approved ? sha : null,
    config_changes_allowed: approved ? paths : [],
    violation_count: Number(blocked) + Number(explicitAny),
  });
  expect(result.stdout.includes("protected-config-modified")).toBe(blocked);
  expect(/slop-guard.toml.*head policy/i.test(result.stderr)).toBe(approved && different);
  expect(result.stderr.includes("Approved by slop-guard.approval: " + paths.join(", "))).toBe(
    approved,
  );
  expect(result.stderr.includes("base has no slop-guard policy")).toBe(base && !basePolicy);
});

it("reports a missing TS policy even on success, and applies approved changes to both scans", () => {
  const dir = repo("[python]");
  const run = capture();
  const args = ["check", dir, "--base", "HEAD", "--json"];
  expect(run(args)).toMatchObject({ code: 0, json: { base_policy_missing: true } });
  fs.writeFileSync(
    path.join(dir, "slop-guard.toml"),
    '[ts]\nrequired_version=">=0.2.0"\nmax_function_loc=1',
  );
  expect(run(args).stdout).toContain("first adoption");
  recordApproval(dir);
  expect(run(args).code).toBe(0);
  fs.writeFileSync(path.join(dir, "slop-guard.toml"), '[ts]\nrequired_version="<0.2.0"');
  recordApproval(dir);
  expect(run(args).stdout).toContain("engine-version-mismatch");
});

it("never reads unapproved head policy or waivers, even when ignored", () => {
  const dir = repo("[ts]\nprotected_paths=[]");
  fs.writeFileSync(path.join(dir, ".gitignore"), "waivers.toml");
  fs.writeFileSync(path.join(dir, "slop-guard.toml"), "broken");
  fs.writeFileSync(path.join(dir, "waivers.toml"), "broken");
  const result = capture()(["check", dir, "--base", "HEAD", "--json"]);
  expect(result.code).toBe(1);
  expect(result.json).toMatchObject({
    violations: [
      { rule: "protected-config-modified", path: "slop-guard.toml" },
      { rule: "protected-config-modified", path: "waivers.toml" },
    ],
  });
});

it("rejects invalid dispatch, extra positionals and empty bases and gives command-specific help", () => {
  const run = capture();
  for (const name of ["constructor", "toString", "__proto__"]) {
    expect(run([name]).code).toBe(2);
    expect(run(["explain", name, "--json"]).code).toBe(2);
  }
  for (const command of ["check", "approve", "init", "doctor", "explain"]) {
    expect(run([command, ".", "extra"]).code).toBe(2);
    for (const flag of ["--help", "-h"]) {
      expect(run([command, flag])).toMatchObject({
        code: 0,
        stdout: expect.stringContaining("Usage: slop-guard-ts " + command),
      });
    }
  }
  expect(run(["check", "--base="]).code).toBe(2);
  expect(run(["--policy-ref", "HEAD"]).stderr).toContain("policy is now read from --base");
  expect(run(["check", "--policy-ref=HEAD"])).toMatchObject({
    code: 2,
    stderr: expect.stringContaining("policy is now read from --base"),
  });
});

it("uses the requested base policy even when the merge base is older", () => {
  const root = repo('[ts]\ndisabled_rules=["no-any-outside-shims"]');
  const git = (...args: string[]) =>
    execFileSync("git", ["-c", "user.name=Test", "-c", "user.email=test@example.org", ...args], {
      cwd: root,
      encoding: "utf8",
    }).trim();
  const ancestor = git("rev-parse", "HEAD");
  fs.writeFileSync(path.join(root, "slop-guard.toml"), "[ts]");
  git("commit", "-qam", "tighten policy");
  const base = git("rev-parse", "HEAD");
  git("checkout", "-q", "--detach", ancestor);
  fs.writeFileSync(path.join(root, "src/a.ts"), "export const a:any=1;");
  const result = capture()(["check", root, "--base", base, "--json"]);
  expect(result.json).toMatchObject({ base_sha: ancestor, policy_sha: base, violation_count: 2 });
  expect(result.stdout).toContain("no-any-outside-shims");
});

it("grandfathers existing debt under the approved policy and reports approved waivers", () => {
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
  recordApproval(root);
  expect(run(args).json).toMatchObject({ ok: true, grandfathered_count: 1, policy_source: "head" });
  fs.writeFileSync(
    path.join(root, "waivers.toml"),
    '[[waiver]]\nrule="max-file-loc"\npath="src/a.ts"\nreason="migration"\nexpires="2099-01-01"',
  );
  recordApproval(root);
  expect(run(args).json).toMatchObject({
    waived_count: 1,
    grandfathered_count: 0,
    config_changes_allowed: ["slop-guard.toml", "src/", "waivers.toml"],
  });
});

it("does not lose a protected change when the Git index suppresses the diff", () => {
  const root = repo("[ts]");
  execFileSync("git", ["update-index", "--assume-unchanged", "slop-guard.toml"], { cwd: root });
  fs.writeFileSync(path.join(root, "slop-guard.toml"), "[ts]\nmax_file_loc=999");
  expect(capture()(["check", root, "--base", "HEAD"]).stdout).toContain(
    "protected-config-modified",
  );
});

it("discloses changed files covered by the approved policy as well as the base", () => {
  const root = repo('[ts]\nextra_protected_paths=["old/"]');
  fs.mkdirSync(path.join(root, "old"));
  fs.writeFileSync(path.join(root, "old/gate.sh"), "exit 0");
  fs.writeFileSync(path.join(root, "new.sh"), "exit 0");
  fs.writeFileSync(path.join(root, "slop-guard.toml"), '[ts]\nextra_protected_paths=["new.sh"]');
  recordApproval(root);
  const result = capture()(["check", root, "--base", "HEAD", "--protect-configs", "--json"]);
  expect(result.json).toMatchObject({
    ok: true,
    config_changes_allowed: ["new.sh", "old/gate.sh", "slop-guard.toml"],
  });
  expect(result.stderr).toContain("new.sh");
});

it.each([
  ["protected-config-modified", "slop-guard.approval"],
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
    const args = ["check", root, "--base", "HEAD", "--protect-configs"];
    expect(run(args).code).toBe(file === "pnpm-lock.yaml" ? 2 : 1);
    if (file === "pnpm-lock.yaml") recordApproval(root);
    else {
      fs.unlinkSync(link);
      fs.writeFileSync(link, "");
      recordApproval(root);
      fs.unlinkSync(link);
      fs.symlinkSync(target, link);
    }
    const symlinkError = { code: 2, stderr: expect.stringMatching(/symlink/i) };
    expect(run(["check", root])).toMatchObject(symlinkError);
    const blocked = {
      code: 1,
      json: {
        policy_source: "base",
        violations: [
          { path: file, rule: "protected-config-modified", blocking: true },
          { path: file, rule: "escaping-symlink", blocking: true },
        ],
      },
    };
    expect(run([...args, "--json"])).toMatchObject(
      file === "pnpm-lock.yaml" ? symlinkError : blocked,
    );
  },
);

it.each(["slop-guard.toml", "waivers.toml"])("refuses to approve linked %s", (file) => {
  const root = repo();
  fs.symlinkSync("src/a.ts", path.join(root, file));
  expect(capture()(["approve", root, "--base", "HEAD"])).toMatchObject({
    code: 2,
    stderr: expect.stringMatching(/symlink/i),
  });
});

it("identifies enclosing policy and protects repo-wide untracked changes for independent members", () => {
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
  fs.writeFileSync(path.join(member, "slop-guard.toml"), "[ts]");
  fs.mkdirSync(path.join(root, ".github"));
  fs.writeFileSync(path.join(root, ".github/ci.yml"), "new");
  recordApproval(member);
  expect(run(["check", member, "--base", "HEAD", "--protect-configs"]).stderr).toContain(
    ".github/ci.yml",
  );
  fs.writeFileSync(path.join(root, ".gitignore"), ".github/ci.yml\n");
  recordApproval(member);
  expect(run(["check", member, "--base", "HEAD", "--protect-configs"]).stderr).toContain(
    ".github/ci.yml",
  );
});

it("discloses approved head-only extends targets on stderr and in JSON", () => {
  const root = repo();
  fs.writeFileSync(path.join(root, "tsconfig.json"), '{"extends":"./rules"}');
  fs.writeFileSync(path.join(root, "rules.json"), "{}");
  recordApproval(root);
  const result = capture()(["check", root, "--base", "HEAD", "--protect-configs", "--json"]);
  expect(result.stderr).toContain("rules.json");
  expect(result.json).toMatchObject({
    config_changes_allowed: ["rules.json", "tsconfig.json"],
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

it("refuses subdirectory defaults after removal of an enclosing base policy", () => {
  const root = repo("[ts]");
  const member = path.join(root, "packages/a");
  fs.mkdirSync(path.join(member, "src"), { recursive: true });
  fs.writeFileSync(path.join(member, "src/a.ts"), "export {};");
  fs.unlinkSync(path.join(root, "slop-guard.toml"));
  expect(capture()(["check", member, "--base", "HEAD"])).toMatchObject({
    code: 2,
    stderr: expect.stringContaining(root),
  });
});

it("returns a clean diagnostic for malformed or escaping compiler inheritance", () => {
  const root = repo("[ts]");
  const run = capture();
  fs.writeFileSync(path.join(root, "tsconfig.json"), "{}");
  recordApproval(root);
  for (const doc of ["{", '{"extends":"../outside"}']) {
    fs.writeFileSync(path.join(root, "tsconfig.json"), doc);
    const approval = run(["approve", root, "--base", "HEAD"]);
    expect(approval.code).toBe(2);
    expect(approval.stderr).not.toMatch(/\n\s+at /);
    const check = run(["check", "--protect-configs", root, "--base", "HEAD"]);
    expect(check.code).toBe(1);
    expect(check.stdout).toContain("protected-config-modified");
    expect(check.stderr).not.toMatch(/\n\s+at /);
  }
});
