import { parseLockfileSnapshot, resolveInstalledPackageVersion } from "../src/checks/lockfile.ts";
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
  ["pnpm-lock.yaml", "lockfileVersion: 9\nimporters: {'/root': {}}"],
  ["package-lock.json", '{"lockfileVersion":3,"packages":{"":{"dependencies":[]}}}'],
  ["package-lock.json", '{"lockfileVersion":3,"packages":{"node_modules/dep":{}}}'],
  ["package-lock.json", '{"lockfileVersion":3,"packages":{"":{"dependencies":{"dep":null}}}}'],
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

it("limits a single unfamiliar lock to dated reviews and still rejects competing locks", () => {
  const root = repo('shim_paths=["src/_shims"]');
  put(root, "yarn.lock", "# yarn lockfile v1");
  put(
    root,
    "src/_shims/dep.ts",
    [
      "/**",
      " * SHIM(dep): Upstream omits support for custom options.",
      " * Remove when: review-by: 2027-01-01",
      " */",
      "export const shim = 1;",
    ].join("\n"),
  );
  const config = loadConfig(root);
  const sha = commit(root);
  expect(runDoctor(root).lockfileKind).toContain("semver shim retirement unavailable");
  expect(scanWorkingTree(root, config, "2026-12-01").findings).toEqual([]);
  put(root, "bun.lockb", "other");
  const both = commit(root);
  expect(scanGitCommit(root, sha, config, "2026-12-01").findings).toEqual([]);
  expect(runDoctor(root).lockfileKind).toContain("CONFLICT");
  for (const report of [
    scanWorkingTree(root, config, "2026-12-01"),
    scanGitCommit(root, both, config, "2026-12-01"),
  ]) {
    expect(report.findings).toContainEqual(
      expect.objectContaining({ rule: "conflicting-lockfiles", blocking: true }),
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

it.each([
  ["dep >= 2.0.0", "dep >= 99.0.0"],
  ["dep >= 2.0.0", "dep > 2.0.0"],
  ["review-by: 2020-01-01", "review-by: 2027-03-01"],
  ["dep >= 2.0.0", "review-by: 2027-03-01"],
])("reports weakened retirement %s to %s including renames as a notice", (before, after) => {
  const root = repo('shim_paths=["src/_shims"]');
  put(root, "package-lock.json", npm);
  const original = "src/_shims/a.ts";
  put(root, original, shim(before));
  const opts = { baseRef: commit(root), todayIso: "2026-12-17" };
  const file = "src/_shims/renamed.ts";
  git(root, "mv", original, file);
  put(root, file, shim(after));
  const result = evaluateCheck(root, undefined, opts);
  expect(result.ok).toBe(true);
  expect(result.policyWeakenings).toContain(`shim retirement trigger weakened or removed: ${file}`);
  fs.unlinkSync(path.join(root, file));
  const removed = evaluateCheck(root, undefined, opts);
  expect(removed.ok).toBe(true);
  expect(removed.policyWeakenings).toEqual([]);
});

it("allows earlier retirement and reports removal of the trigger", () => {
  const root = repo('shim_paths=["src/_shims"]');
  const file = "src/_shims/a.ts";
  put(root, file, shim("review-by: 2027-04-01"));
  const options = { baseRef: commit(root), todayIso: "2026-12-17" };
  put(root, file, shim("review-by: 2027-02-01"));
  const earlier = evaluateCheck(root, undefined, options);
  expect(earlier.ok).toBe(true);
  expect(earlier.policyWeakenings).toEqual([]);
  put(root, file, shim("review-by: 2027-04-01").replace(/.*Remove when:.*\n/, ""));
  const stripped = evaluateCheck(root, undefined, options);
  expect(stripped.violations.map((f) => f.rule)).toContain("shim-missing-remove-when");
  expect(stripped.policyWeakenings).toContain(
    `shim retirement trigger weakened or removed: ${file}`,
  );
});

it("recognizes unstaged moves whose metadata edit defeats Git similarity detection", () => {
  const root = repo('shim_paths=["src/_shims"]');
  const file = "src/_shims/old.ts";
  put(root, file, shim("review-by: 2020-01-01"));
  const baseRef = commit(root);
  fs.unlinkSync(path.join(root, file));
  put(root, "src/_shims/new.ts", shim("review-by: 2027-02-01"));
  expect(
    evaluateCheck(root, undefined, { baseRef, todayIso: "2026-12-17" }).policyWeakenings,
  ).toContain("shim retirement trigger weakened or removed: src/_shims/new.ts");
});

it.each([false, true])(
  "reports edited shim moves regardless of Git similarity, committed=%s",
  (committed) => {
    const root = repo('shim_paths=["src/_shims"]');
    const old = "src/_shims/old.ts";
    put(root, old, shim("review-by: 2020-01-01"));
    const baseRef = commit(root);
    fs.unlinkSync(path.join(root, old));
    const moved = "src/_shims/moved.ts";
    put(
      root,
      moved,
      shim("review-by: 2027-02-01").replace("export ", "export  ") +
        (committed
          ? Array.from(
              { length: 15 },
              (_, i) => "\nexport const padding" + String(i) + "='long enough';",
            ).join("")
          : ""),
    );
    if (committed) commit(root);
    const result = evaluateCheck(root, undefined, {
      baseRef,
      todayIso: "2026-12-17",
    });
    expect(result.ok).toBe(true);
    expect(result.policyWeakenings).toEqual([
      `shim retirement trigger weakened or removed: ${moved}`,
    ]);
  },
);

it("reports edited moves to ignored shim names without flagging pure deletions", () => {
  const root = repo('shim_paths=["src/_shims"]');
  const old = "src/_shims/old.ts";
  const moved = "src/_shims/hidden.ts";
  put(root, ".gitignore", moved);
  put(root, old, shim("review-by: 2020-01-01"));
  const options = { baseRef: commit(root), todayIso: "2026-12-17" };
  fs.unlinkSync(path.join(root, old));
  const deleted = evaluateCheck(root, undefined, options);
  expect(deleted.ok).toBe(true);
  expect(deleted.policyWeakenings).toEqual([]);
  put(root, moved, shim("review-by: 2027-02-01") + "\nexport const extra=1;");
  expect(evaluateCheck(root, undefined, options).policyWeakenings).toContain(
    `shim retirement trigger weakened or removed: ${moved}`,
  );
});

it("preserves unchanged-body detection across unstaged package changes", () => {
  const root = repo('shim_paths=["src/_shims"]');
  const old = "src/_shims/old.ts";
  put(root, old, shim("review-by: 2020-01-01"));
  const baseRef = commit(root);
  fs.unlinkSync(path.join(root, old));
  put(root, "src/_shims/new.ts", shim("review-by: 2027-02-01").replace("SHIM(dep)", "SHIM(other)"));
  expect(
    evaluateCheck(root, undefined, { baseRef, todayIso: "2026-12-17" }).policyWeakenings,
  ).toContain("shim retirement trigger weakened or removed: src/_shims/new.ts");
});

it("checks the workspace importer after a pnpm package manager document", () => {
  const root = repo("");
  const preamble =
    "---\nlockfileVersion: '9.0'\nimporters:\n  .:\n    configDependencies: {}\n    packageManagerDependencies:\n      pnpm: {version: 12.29.0}\n---\n";
  put(root, "pnpm-lock.yaml", preamble + pnpm);
  const lock = parseLockfileSnapshot({
    pnpmLockText: preamble + pnpm.replace("  .:", "  packages/app:"),
    packageLockText: null,
    unsupportedLockNames: [],
  });
  expect(resolveInstalledPackageVersion(lock, "packages/app/src/_shims/dep.ts", "dep")).toEqual({
    status: "resolved",
    version: "2.0.0",
    importer: "packages/app",
  });
  expect(runDoctor(root).lockfileKind).toBe("pnpm-lock.yaml");
  for (const invalid of [
    preamble + "{",
    preamble.replace("9.0", "8.0") + pnpm,
    pnpm + "\n---\n" + pnpm,
    "{\n---\n" + pnpm,
  ]) {
    put(root, "pnpm-lock.yaml", invalid);
    expect(runDoctor(root).lockfileKind).toContain("CONFLICT");
  }
});
it("checks a package import redirected from a trusted local file to fs", () => {
  const root = repo('domain_paths=["src"]');
  put(root, "package.json", '{"imports":{"#*":"./src/*"}}');
  put(root, "src/x.ts", "export {};");
  const baseRef = commit(root);
  put(root, "package.json", '{"imports":{"#x":"fs"}}');
  put(root, "src/a.ts", 'import fs from "#x";');
  expect(evaluateCheck(root, loadConfig(root), { baseRef }).violations).toContainEqual(
    expect.objectContaining({ rule: "domain-purity" }),
  );
});

it("reports surviving shim changes after deletion even with a changed tag and body", () => {
  const root = repo('shim_paths=["src/_shims"]');
  const old = "src/_shims/old.ts";
  put(root, old, shim("review-by: 2020-01-01"));
  const baseRef = commit(root);
  fs.unlinkSync(path.join(root, old));
  const moved = "src/_shims/moved.ts";
  put(
    root,
    moved,
    shim("review-by: 2027-06-01").replace("SHIM(dep)", "SHIM(other-dep)").replace("=", "= "),
  );
  expect(
    evaluateCheck(root, undefined, { baseRef, todayIso: "2026-12-17" }).policyWeakenings,
  ).toContain(`shim retirement trigger weakened or removed: ${moved}`);
});

it("includes a moved shim under a newly ignored directory in weakening notices", () => {
  const root = repo('shim_paths=["src/_shims"]');
  const old = "src/_shims/old.ts";
  put(root, old, shim("review-by: 2020-01-01"));
  const baseRef = commit(root);
  fs.unlinkSync(path.join(root, old));
  const moved = "src/_shims/sub/new.ts";
  put(root, ".gitignore", "src/_shims/sub/\n");
  put(root, moved, shim("review-by: 2027-02-01"));
  const options = { baseRef, todayIso: "2026-12-17" };
  expect(evaluateCheck(root, undefined, options).policyWeakenings).toContain(
    `shim retirement trigger weakened or removed: ${moved}`,
  );
});
