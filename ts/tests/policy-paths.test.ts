import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, expect, it } from "vitest";
import { evaluateCheck, loadConfig, runDoctor, scanWorkingTree } from "../src/index.ts";

const dirs: string[] = [];
function put(root: string, files: Record<string, string>) {
  for (const [file, text] of Object.entries(files)) {
    const dest = path.join(root, file);
    fs.mkdirSync(path.dirname(dest), { recursive: true });
    fs.writeFileSync(dest, text);
  }
}
function git(root: string, ...args: string[]) {
  execFileSync("git", ["-c", "user.email=test@example.org", "-c", "user.name=Test", ...args], {
    cwd: root,
  });
}
function repo(files: Record<string, string> = {}) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "sg-policy-paths-"));
  dirs.push(dir);
  git(dir, "init", "-q");
  put(dir, { "src/a.ts": "export const a=1;", ...files });
  git(dir, "add", "-f", ".");
  git(dir, "commit", "-qm", "base");
  return dir;
}
afterEach(() => {
  for (const dir of dirs.splice(0)) fs.rmSync(dir, { force: true, recursive: true });
});

it.each([
  ["extra_allowed_tool_configs", "../../x"],
  ["allowed_tool_configs", "/package.json"],
  ["extra_protected_paths", "rules.json"],
  ["extra_protected_paths", "sub/../rules.json"],
  ["protected_paths", "scripts/*"],
  ["source_roots", "."],
  ["test_roots", "./"],
  ["allowed_ambient_paths", "missing.d.ts"],
  ["allowed_js_paths", "missing.js"],
  ["guardrails_test_exempt_paths", "test/missing.ts"],
  ["extra_allowed_tool_configs", "scripts/config.json"],
  ["source_roots", "C:/x"],
  ["test_roots", ""],
  ["source_roots", "src/**"],
])("rejects invalid %s value %s against the trusted tree", (key, value) => {
  const root = repo({ "slop-guard.toml": `[ts]\n${key}=[${JSON.stringify(value)}]` });
  expect(() => loadConfig(root)).toThrow(key);
  put(root, { "rules.json": "{}", "scripts/config.json": "{}" });
  expect(() => loadConfig(root, "HEAD")).toThrow(JSON.stringify(value));
});

it("follows local tsconfig extends arrays, extensionless chains and cycles and protects gate directories", () => {
  const root = repo({
    "package.json": '{"workspaces":["packages/*"]}',
    "packages/a/package.json": "{}",
    "packages/a/src/index.ts": "export const b=2;",
    "packages/a/tsconfig.json": '{// compiler\n"extends":["../../rules","../../shared.json",],}',
    "shared.json": "{}",
    "rules.json": '{"extends":"./strict.json"}',
    "strict.json": '{"extends":"./rules.json"}',
    "slop-guard.toml": '[ts]\nprotected_paths=[]\nextra_protected_paths=["./scripts/"]',
    "scripts/check.sh": "exit 1",
    "scripts/helper.sh": "exit 1",
  });
  put(root, {
    "strict.json": "{}",
    "shared.json": '{"strict":false}',
    "scripts/helper.sh": "exit 0",
    "packages/a/package.json": '{"scripts":{}}',
  });
  const result = evaluateCheck(root, undefined, { baseRef: "HEAD", protectConfigs: true });
  expect(result.violations.map((f) => f.path)).toEqual([
    "packages/a/package.json",
    "scripts/helper.sh",
    "shared.json",
    "strict.json",
  ]);
  expect(
    evaluateCheck(root, undefined, {
      baseRef: "HEAD",
      protectConfigs: true,
      allowConfigChanges: true,
    }).configChangesAllowed,
  ).toEqual(result.violations.map((f) => f.path));
});
it("protects ancestors including previously absent parents of default gate files", () => {
  const root = repo({ "other/check.sh": "exit 0" });
  fs.symlinkSync("other", path.join(root, "scripts"));
  const result = evaluateCheck(root, undefined, { baseRef: "HEAD", protectConfigs: true });
  expect(result.violations).toContainEqual(
    expect.objectContaining({ path: "scripts", rule: "protected-config-modified" }),
  );
});
it("finds declared npm members and multi-segment globs identically on disk and at base", () => {
  const root = repo({
    "package.json": '{"workspaces":{"packages":["packages/*/*"]}}',
    "packages/org/member/package.json": "{}",
    "packages/org/member/src/code.ts": "export const a=1;",
    "outside/src/code.ts": "export const b=2;",
  });
  const member = path.join(root, "packages/org/member");
  expect(runDoctor(member).ancestorPolicyRoot).toBe(root);
  expect(runDoctor(path.join(root, "outside")).ancestorPolicyRoot).toBeNull();
  expect(runDoctor(root).workspaceMembers).toEqual(["packages/org/member"]);
  expect(loadConfig(root, "HEAD").sourceRoots).toEqual(["packages/org/member/src", "src"]);
  expect(scanWorkingTree(root, loadConfig(root)).findings).toEqual([]);
});

it.each(["test", "tests", "__tests__", "new-folder", "packages/a/test"])(
  "blocks uncovered new code in %s without granting test privileges",
  (dir) => {
    const root = repo({
      "package.json": '{"workspaces":["packages/*"]}',
      "packages/a/package.json": "{}",
      "packages/a/src/a.ts": "export const a=1;",
    });
    put(root, { [dir + "/hidden.test.ts"]: 'import test from "node:test";test.skip("a",()=>{});' });
    for (const allowConfigChanges of [false, true]) {
      const result = evaluateCheck(root, undefined, { baseRef: "HEAD", allowConfigChanges });
      expect(result.violations).toContainEqual(
        expect.objectContaining({
          blocking: true,
          path: dir + "/hidden.test.ts",
          message: expect.stringContaining("reviewed policy"),
        }),
      );
    }
  },
);

it("does not lose a second test directory or grant privileges when another directory exists", () => {
  const root = repo({ "test/other.ts": "export {};" });
  put(root, { "tests/hidden.ts": "export const a:any=1;" });
  const result = evaluateCheck(root, undefined, { baseRef: "HEAD" });
  expect(result.violations.map((f) => f.path)).toContain("tests/hidden.ts");
  put(root, { "slop-guard.toml": '[ts]\ntest_roots=["tests","test"]' });
  expect(evaluateCheck(root, undefined, { baseRef: "HEAD", allowConfigChanges: true }).ok).toBe(
    true,
  );
});

it("keeps tracked ignored and excluded files visible, including literal backslashes on Linux", () => {
  const root = repo({
    ".gitignore": "dist/\nnode_modules/\n.venv/\n",
    "slop-guard.toml": '[ts]\nexclude_paths=["src/hidden"]',
  });
  const files = [
    "dist/ignore.ts",
    "src/node_modules/b.ts",
    "src/hidden/ignore.ts",
    "scripts/.venv/package.json",
  ];
  if (path.sep === "/") files.push("src/h\\ide.ts");
  for (const file of files)
    put(root, { [file]: file.endsWith(".ts") ? "export const x:any=1;" : "{}" });
  git(root, "add", "-f", ".");
  git(root, "commit", "-qm", "changes");
  const hits = evaluateCheck(root, undefined, { baseRef: "HEAD^" }).violations.map(
    (f) => f.rule + ":" + f.path,
  );
  expect(hits).toEqual(
    expect.arrayContaining([
      "tracked-gitignored-file:dist/ignore.ts",
      "tracked-gitignored-file:src/node_modules/b.ts",
      "no-shadow-tool-config:scripts/.venv/package.json",
      ...files.filter((f) => f.startsWith("src/")).map((f) => "no-any-outside-shims:" + f),
    ]),
  );
});

it.each(["venv", ".venv", "node_modules", "dist"])(
  "prunes only ignored untracked %s inputs",
  (name) => {
    const root = repo({ ".gitignore": name + "/\n" });
    const dir = "src/" + name;
    put(root, {
      [dir + "/lib/package.json"]: "{}",
      [dir + "/lib/file.ts"]: "export const x:any=1;",
    });
    expect(scanWorkingTree(root, loadConfig(root)).findings).toEqual([]);
    fs.writeFileSync(path.join(root, ".gitignore"), "");
    expect(scanWorkingTree(root, loadConfig(root)).findings.map((f) => f.rule)).toEqual(
      expect.arrayContaining(["no-shadow-tool-config", "no-any-outside-shims"]),
    );
  },
);

it("detects real embedded git metadata before pruning it", () => {
  const root = repo();
  git(root, "init", "-q", "src/sub");
  expect(scanWorkingTree(root, loadConfig(root)).findings.map((f) => f.rule)).toContain(
    "no-embedded-git-repo",
  );
});

it("does not let ignored symlinks hide changes to protected ancestors", () => {
  const root = repo({ ".gitignore": "scripts\n", "other/check.sh": "exit 0" });
  fs.symlinkSync("other", path.join(root, "scripts"));
  const result = evaluateCheck(root, undefined, { baseRef: "HEAD", protectConfigs: true });
  expect(result.violations).toContainEqual(
    expect.objectContaining({ path: "scripts", rule: "protected-config-modified" }),
  );
});
