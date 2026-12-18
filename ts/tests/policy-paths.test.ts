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
