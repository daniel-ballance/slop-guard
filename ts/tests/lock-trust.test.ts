import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, expect, it } from "vitest";
import {
  evaluateCheck,
  loadConfig,
  runDoctor,
  scanGitCommit,
  scanWorkingTree,
} from "../src/index.ts";

const dirs: string[] = [];
function put(root: string, name: string, text: string) {
  const dest = path.join(root, name);
  fs.mkdirSync(path.dirname(dest), { recursive: true });
  fs.writeFileSync(dest, text);
}
function repo(policy: string) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "sg-lock-"));
  dirs.push(root);
  put(root, "src/a.ts", "export const a = 1;");
  put(root, "slop-guard.toml", "[ts]\n" + policy);
  return root;
}
function git(root: string, ...args: string[]) {
  return execFileSync(
    "git",
    ["-c", "user.name=Test", "-c", "user.email=test@example.org", ...args],
    { cwd: root, encoding: "utf8" },
  ).trim();
}
function commit(root: string) {
  git(root, "init", "-q");
  git(root, "add", ".");
  git(root, "commit", "-qm", "base");
  return git(root, "rev-parse", "HEAD");
}
afterEach(() => {
  for (const dir of dirs.splice(0)) fs.rmSync(dir, { recursive: true, force: true });
});

const npm = '{"lockfileVersion":3,"packages":{"node_modules/dep":{"version":"1.0.0"}}}';
const pnpm =
  "lockfileVersion: '9.0'\nimporters:\n  .:\n    dependencies:\n      dep: {version: 2.0.0}";
it.each([
  ["pnpm-lock.yaml", "{"],
  ["pnpm-lock.yaml", "lockfileVersion: 8\nimporters: {}"],
  ["pnpm-lock.yaml", "lockfileVersion: 9\nimporters: {.: []}"],
  ["pnpm-lock.yaml", "lockfileVersion: 9\nimporters: {.: {dependencies: {a: {}}}}"],
  ["package-lock.json", "{"],
  ["package-lock.json", '{"lockfileVersion":77,"packages":{}}'],
  ["package-lock.json", '{"lockfileVersion":3,"packages":[]}'],
  ["package-lock.json", '{"lockfileVersion":3,"packages":{"":false}}'],
] as const)("rejects malformed authority %s %s without a shim", (file, text) => {
  const root = repo(`authoritative_lockfile="${file}"`);
  put(root, file, text);
  const result = scanWorkingTree(root, loadConfig(root));
  expect(result.findings).toContainEqual(
    expect.objectContaining({ rule: "conflicting-lockfiles", blocking: true }),
  );
  expect(runDoctor(root).lockfileKind).toContain("CONFLICT");
});

it("shares the missing authority, third lock and dual decisions with doctor", () => {
  const root = repo('authoritative_lockfile="pnpm-lock.yaml"');
  put(root, "package-lock.json", npm);
  expect(runDoctor(root).lockfileKind).toContain("missing");
  put(root, "pnpm-lock.yaml", pnpm);
  expect(runDoctor(root).lockfileKind).toContain("package-lock.json");
  put(root, "npm-shrinkwrap.json", "{}");
  expect(runDoctor(root).lockfileKind).toContain("npm-shrinkwrap");
  const sha = commit(root);
  for (const report of [
    scanWorkingTree(root, loadConfig(root)),
    scanGitCommit(root, sha, loadConfig(root)),
  ]) {
    expect(report.findings).toContainEqual(
      expect.objectContaining({ rule: "conflicting-lockfiles", path: "npm-shrinkwrap.json" }),
    );
  }
});

it("blocks unaccounted member resolution inputs", () => {
  const root = repo("");
  put(root, "package.json", '{"workspaces":["packages/*"]}');
  put(root, "packages/a/package.json", "{}");
  const sha = commit(root);
  const paths = [
    "pnpm-workspace.yaml",
    "yarn.lock",
    "npm-shrinkwrap.json",
    "pnpm-lock.yaml",
    "package-lock.json",
    "package.json",
  ];
  for (const name of paths) put(root, "packages/a/" + name, '{"overrides":{"dep":"1.0.0"}}');
  const result = evaluateCheck(root, undefined, { baseRef: sha });
  expect(result.violations.map((f) => f.path)).toEqual(
    expect.arrayContaining(paths.map((name) => "packages/a/" + name)),
  );
});

function shim(trigger: string) {
  return `/**
 * SHIM(dep): Upstream parser drops required input fields.
 * Remove when: ${trigger}
 */
export const shim: any = 1;`;
}

it.each(["pnpm-lock.yaml", "package-lock.json"])(
  "retires against either lock under %s",
  (authority) => {
    const root = repo(`authoritative_lockfile="${authority}"\nshim_paths=["src/_shims"]`);
    put(root, "package-lock.json", npm);
    put(root, "pnpm-lock.yaml", pnpm);
    put(root, "src/_shims/b.ts", shim("dep >= 2.0.0"));
    expect(scanWorkingTree(root, loadConfig(root)).findings.map((f) => f.rule)).toContain(
      "shim-retirement-due",
    );
    put(root, "package-lock.json", npm.replace("1.0.0", "3.0.0"));
    put(root, "pnpm-lock.yaml", pnpm.replace("2.0.0", "1.0.0"));
    expect(scanWorkingTree(root, loadConfig(root)).findings.map((f) => f.rule)).toContain(
      "shim-retirement-due",
    );
  },
);
