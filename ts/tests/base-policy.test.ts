import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, expect, it, vi } from "vitest";
import { main } from "../src/index.ts";

const dirs: string[] = [];
function repo(policy?: string): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "base-policy-"));
  dirs.push(dir);
  fs.mkdirSync(path.join(dir, "src"));
  fs.writeFileSync(path.join(dir, "src/a.ts"), "export const a = 1;");
  if (policy !== undefined) fs.writeFileSync(path.join(dir, "slop-guard.toml"), policy);
  for (const args of [
    ["init", "-q"],
    ["add", "."],
    ["-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "base"],
  ])
    execFileSync("git", args, { cwd: dir });
  return dir;
}

afterEach(() => {
  for (const dir of dirs.splice(0)) fs.rmSync(dir, { force: true, recursive: true });
});

function capture() {
  const out = vi.spyOn(console, "log").mockImplementation(() => {});
  const err = vi.spyOn(console, "error").mockImplementation(() => {});
  return (args: string[]) => {
    out.mockClear();
    err.mockClear();
    const code = main(args);
    const stdout = out.mock.calls.flat().join("\n");
    const stderr = err.mock.calls.flat().join("\n");
    const json: unknown = stdout.startsWith("{") ? JSON.parse(stdout) : null;
    return { code, stdout, stderr, json };
  };
}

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
  if (allow) args.push("--allow-config-changes");
  const result = capture()(args);
  const invalid = !base && (protect || allow);
  const sha = expect.stringMatching(/^[a-f0-9]{40}$/);
  const different = basePolicy || headPolicy;
  const approved = base && different && allow;
  const blocked = base && different && !allow;
  const explicitAny = !headPolicy || (base && !approved);
  expect(result.code).toBe(invalid ? 2 : blocked || explicitAny ? 1 : 0);
  if (invalid) return;
  expect(result.json).toMatchObject({
    policy_source: !base ? "worktree" : approved ? "head" : "base",
    policy_sha: base && !approved ? sha : null,
    config_changes_allowed: approved ? ["slop-guard.toml"] : [],
    violation_count: Number(blocked) + Number(explicitAny),
  });
  expect(result.stdout.includes("protected-config-modified")).toBe(blocked);
  expect(/slop-guard.toml.*head policy/i.test(result.stderr)).toBe(approved);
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
  expect(run([...args, "--allow-config-changes"]).code).toBe(0);
  fs.writeFileSync(path.join(dir, "slop-guard.toml"), '[ts]\nrequired_version="<0.2.0"');
  expect(run([...args, "--allow-config-changes"]).stdout).toContain("engine-version-mismatch");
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
  expect(run(["check", "--policy-ref=HEAD"])).toMatchObject({
    code: 2,
    stderr: expect.stringContaining("policy is now read from --base"),
  });
});
