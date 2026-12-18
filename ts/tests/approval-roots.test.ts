import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { expect, it, vi } from "vitest";
import { approvalFor, readApproval } from "../src/approval-record.ts";
import { approve } from "../src/approve.ts";
import { changesToApprove } from "../src/config-selection.ts";
import { evaluateCheck } from "../src/index.ts";
import { capture, cloneRepo, commit, recordApproval, repo } from "./policy-repo.ts";

function add(root: string, file: string, text = "export {};") {
  fs.mkdirSync(path.dirname(path.join(root, file)), { recursive: true });
  fs.writeFileSync(path.join(root, file), text);
}

function workspace() {
  const root = repo("[ts]");
  add(root, "package.json", '{"workspaces":["packages/*"]}');
  add(root, "packages/a/package.json", "{}");
  add(root, "packages/a/src/a.ts");
  commit(root);
  return root;
}

const options = { baseRef: "HEAD", protectConfigs: true };

it("invalidates unrelated approval when inferred test and manifest-less member roots appear", () => {
  const root = workspace();
  add(root, ".editorconfig", "root = true");
  recordApproval(root);
  expect(readApproval(root, "ts")?.paths).toEqual([".editorconfig"]);
  expect(evaluateCheck(root, undefined, options)).toMatchObject({ ok: true, policySource: "head" });
  const files = ["packages/sneaky/tests/sneaky.ts", "tests/big.ts"];
  for (const file of files) add(root, file);
  const run = capture();
  const args = ["check", root, "--base", "HEAD", "--json"];
  const stale = run(args);
  expect(stale).toMatchObject({
    code: 1,
    json: {
      policy_source: "base",
      config_changes_allowed: [],
      violations: files.map((file) => ({ path: file, rule: "missing-src-tree" })),
    },
  });
  expect(run([...args, "--protect-configs"]).json).toMatchObject({
    policy_source: "base",
    violations: [
      { path: ".editorconfig" },
      { path: "slop-guard.approval" },
      ...files.map((file) => ({ path: file })),
    ],
  });
  fs.unlinkSync(path.join(root, "slop-guard.approval"));
  expect(run(args)).toEqual(stale);
  const log = vi.spyOn(console, "log").mockImplementation(() => {});
  log.mockClear();
  const prompt = vi.fn<(prompt: string) => string>(() => "approve");
  expect(approve(root, "HEAD", true, prompt)).toBe(0);
  expect(prompt).toHaveBeenCalledWith('Type "approve" to record approval of these 4 path(s): ');
  expect(log.mock.calls.flat().slice(0, 5)).toEqual([
    "added  .editorconfig",
    "new root  packages/sneaky/ (source)",
    "new root  packages/sneaky/tests/ (test)",
    "new root  tests/ (test)",
    expect.stringMatching(/ diff --no-relative --ignore-submodules=none HEAD -- \.editorconfig$/),
  ]);
  const paths = [".editorconfig", "packages/sneaky/", "packages/sneaky/tests/", "tests/"];
  expect(readApproval(root, "ts")?.paths).toEqual(paths);
  expect(run(args)).toMatchObject({
    code: 0,
    json: { policy_source: "head", config_changes_allowed: paths },
    stderr:
      "Approved by slop-guard.approval: " +
      paths.join(", ") +
      ". The head policy is in effect for both scans.",
  });
});

it.each([
  ["tests", "test"],
  ["packages/new/src", "source"],
] as const)("approves only a new root %s until another appears", (dir, kind) => {
  const root = workspace();
  add(root, dir + "/one.ts");
  expect(evaluateCheck(root, undefined, options).violations).toMatchObject([
    { path: dir + "/one.ts", rule: "missing-src-tree" },
  ]);
  const out = vi.spyOn(console, "log").mockImplementation(() => {});
  recordApproval(root);
  expect(out).toHaveBeenCalledWith(`new root  ${dir}/ (${kind})`);
  expect(out.mock.calls.flat()).toEqual([
    `new root  ${dir}/ (${kind})`,
    expect.stringContaining("Commit slop-guard.approval"),
  ]);
  expect(readApproval(root, "ts")).toEqual(
    approvalFor([{ path: dir + "/", base: "-", head: kind }]),
  );
  add(root, dir + "/two.ts");
  expect(evaluateCheck(root, undefined, options)).toMatchObject({
    ok: true,
    policySource: "head",
    configChangesAllowed: [dir + "/"],
  });
  add(root, "test/another.ts");
  const stale = evaluateCheck(root, undefined, options);
  expect(stale).toMatchObject({ ok: false, policySource: "base", configChangesAllowed: [] });
  expect(stale.violations.map((v) => v.rule)).toEqual(Array<string>(3).fill("missing-src-tree"));
});

it.each([
  ["", ["slop-guard.toml", "src/", "tests/"]],
  ['source_roots=["src"]', ["slop-guard.toml", "tests/"]],
  ['test_roots=["tests"]', ["slop-guard.toml", "src/"]],
  ['source_roots=["src"]\ntest_roots=["tests"]', ["slop-guard.toml"]],
] as const)("lists only inferred roots on first adoption with %s", (settings, paths) => {
  const root = repo();
  add(root, "tests/a.ts");
  add(root, "slop-guard.toml", "[ts]\n" + settings);
  recordApproval(root);
  expect(readApproval(root, "ts")?.paths).toEqual(paths);
  expect(evaluateCheck(root, undefined, options)).toMatchObject({
    ok: true,
    policySource: "head",
    configChangesAllowed: paths,
  });
});

it("compares root kinds separately and lists a shared inferred path once", () => {
  const root = repo('[ts]\nsource_roots=["src","tests"]\ntest_roots=[]');
  add(root, "tests/t.ts");
  add(root, "package.json", '{"workspaces":["tests","test"]}');
  commit(root);
  add(root, "slop-guard.toml", "[ts]");
  add(root, "test/new.ts");
  expect(changesToApprove(root, "HEAD").slice(1)).toEqual([
    { path: "test/", base: "-", head: "source+test" },
    { path: "tests/", base: "source", head: "source+test" },
  ]);
  recordApproval(root);
  expect(readApproval(root, "ts")?.paths).toEqual(["slop-guard.toml", "test/", "tests/"]);
  expect(evaluateCheck(root, undefined, options).policySource).toBe("head");
});

function indexSubmodules(root: string, dirs: readonly string[]) {
  const sha = execFileSync("git", ["rev-parse", "HEAD"], { cwd: root, encoding: "utf8" }).trim();
  for (const dir of dirs) {
    execFileSync("git", ["update-index", "--add", "--cacheinfo", "160000," + sha + "," + dir], {
      cwd: root,
    });
  }
}

it("keeps indexed submodule checkouts out of workspace and test root inference", () => {
  const root = workspace();
  indexSubmodules(root, ["packages/sub", "tests", "packages/a/test"]);
  add(root, ".editorconfig", "root = true");
  recordApproval(root);
  expect(readApproval(root, "ts")?.paths).toEqual([".editorconfig"]);
  add(root, "packages/sub/tests/data", "");
  add(root, "packages/sub/src/data", "");
  add(root, "packages/a/test/data", "");
  add(root, "tests/data", "");
  expect(evaluateCheck(root, undefined, options)).toMatchObject({
    policySource: "head",
    configChangesAllowed: [".editorconfig"],
    config: { sourceRoots: ["packages/a/src", "src"], testRoots: [] },
  });
});

it("falls back to the base policy when an inferred source root disappears after approval", () => {
  const root = workspace();
  add(root, ".editorconfig", "root = true");
  recordApproval(root);
  expect(evaluateCheck(root, undefined, options)).toMatchObject({
    ok: true,
    policySource: "head",
    configChangesAllowed: [".editorconfig"],
  });
  fs.rmSync(path.join(root, "src"), { recursive: true });
  const run = capture();
  const args = ["check", root, "--base", "HEAD", "--json"];
  const stale = run(args);
  expect(stale).toMatchObject({
    code: 1,
    json: {
      policy_source: "base",
      config_changes_allowed: [],
      violations: [{ rule: "missing-src-tree", path: "src" }],
    },
  });
  expect(run([...args, "--protect-configs"]).json).toMatchObject({
    policy_source: "base",
    violations: [{ path: ".editorconfig" }, { path: "slop-guard.approval" }, { path: "src" }],
  });
  fs.unlinkSync(path.join(root, "slop-guard.approval"));
  expect(run(args)).toEqual(stale);
});

it.each([
  ["src", "source"],
  ["tests", "test"],
] as const)("approves just the removal of an inferred %s root", (dir, kind) => {
  const root = workspace();
  add(root, "tests/a.ts");
  commit(root);
  fs.rmSync(path.join(root, dir), { recursive: true });
  const log = vi.spyOn(console, "log").mockImplementation(() => {});
  recordApproval(root);
  const file = dir + "/";
  expect(log.mock.calls.flat()).toEqual([
    `removed root  ${file} (${kind})`,
    expect.stringContaining("Commit slop-guard.approval"),
  ]);
  expect(readApproval(root, "ts")).toEqual(approvalFor([{ path: file, base: kind, head: "-" }]));
  const run = capture();
  expect(run(["check", root, "--base", "HEAD", "--protect-configs", "--json"])).toMatchObject({
    code: 0,
    json: { policy_source: "head", config_changes_allowed: [file] },
    stderr:
      "Approved by slop-guard.approval: " + file + ". The head policy is in effect for both scans.",
  });
});

it("lists a path moving between root kinds once as a changed root", () => {
  const root = repo('[ts]\nsource_roots=["src","tests"]\ntest_roots=[]');
  add(root, "tests/unit.ts");
  commit(root);
  add(root, "slop-guard.toml", "[ts]");
  const log = vi.spyOn(console, "log").mockImplementation(() => {});
  recordApproval(root);
  expect(log.mock.calls.flat().slice(0, 3)).toEqual([
    "modified  slop-guard.toml",
    "changed root  tests/ (source -> test)",
    expect.stringMatching(/ HEAD -- slop-guard.toml$/),
  ]);
  expect(readApproval(root, "ts")?.paths).toEqual(["slop-guard.toml", "tests/"]);
  expect(evaluateCheck(root, undefined, options)).toMatchObject({ ok: true, policySource: "head" });
});

it.each([undefined, "[python]"])(
  "uses base inference without a TypeScript policy (%s)",
  (policy) => {
    const root = repo(policy);
    const run = capture();
    expect(run(["approve", root, "--base", "HEAD"])).toMatchObject({
      code: 0,
      stdout: "No protected changes to approve.",
      stderr: "",
    });
    expect(readApproval(root, "ts")).toBeNull();
    add(root, "tests/a.ts");
    recordApproval(root);
    expect(readApproval(root, "ts")?.paths).toEqual(["tests/"]);
    expect(evaluateCheck(root, undefined, options)).toMatchObject({
      ok: true,
      policySource: "head",
      configChangesAllowed: ["tests/"],
    });
  },
);

it("drops a base-inferred source directory replaced by a regular file after approval", () => {
  const root = workspace();
  add(root, ".editorconfig", "root = true");
  recordApproval(root);
  expect(evaluateCheck(root, undefined, options).policySource).toBe("head");
  fs.rmSync(path.join(root, "src"), { recursive: true });
  add(root, "src", "regular file");
  expect(evaluateCheck(root, undefined, options)).toMatchObject({
    ok: false,
    policySource: "base",
    configChangesAllowed: [],
    violations: [{ path: ".editorconfig" }, { path: "slop-guard.approval" }],
  });
  recordApproval(root);
  expect(readApproval(root, "ts")?.paths).toEqual([".editorconfig", "src/"]);
  expect(evaluateCheck(root, undefined, options)).toMatchObject({
    ok: true,
    policySource: "head",
    config: { sourceRoots: ["packages/a/src"] },
  });
});

it("invalidates unrelated approval when a test workspace gains the source kind", () => {
  const root = repo("[ts]");
  add(root, "package.json", '{"workspaces":["tests"]}');
  add(root, "tests/src/a.ts");
  add(root, "tests/unit.ts");
  commit(root);
  add(root, ".editorconfig", "root = true");
  recordApproval(root);
  expect(evaluateCheck(root, undefined, options)).toMatchObject({
    ok: true,
    policySource: "head",
    configChangesAllowed: [".editorconfig"],
    config: { sourceRoots: ["src", "tests/src"], testRoots: ["tests"] },
  });
  fs.rmSync(path.join(root, "tests/src"), { recursive: true });
  expect(evaluateCheck(root, undefined, options)).toMatchObject({
    ok: false,
    policySource: "base",
    configChangesAllowed: [],
    violations: [{ path: ".editorconfig" }, { path: "slop-guard.approval" }, { path: "tests/src" }],
  });
  expect(changesToApprove(root, "HEAD").slice(1)).toEqual([
    { path: "tests/", base: "test", head: "source+test" },
    { path: "tests/src/", base: "source", head: "-" },
  ]);
  const log = vi.spyOn(console, "log").mockImplementation(() => {});
  recordApproval(root);
  expect(log.mock.calls.flat().slice(1, 3)).toEqual([
    "changed root  tests/ (test -> source+test)",
    "removed root  tests/src/ (source)",
  ]);
  expect(evaluateCheck(root, undefined, options)).toMatchObject({
    ok: true,
    policySource: "head",
    configChangesAllowed: [".editorconfig", "tests/", "tests/src/"],
    config: { sourceRoots: ["src", "tests"], testRoots: ["tests"] },
  });
});

it("rejects a new test root's approval when a new base makes it a source root too", () => {
  const root = repo("[ts]");
  add(root, "tests/unit.ts");
  recordApproval(root);
  const before = readApproval(root, "ts");
  expect(changesToApprove(root, "HEAD")).toEqual([{ path: "tests/", base: "-", head: "test" }]);
  expect(before).toEqual({
    paths: ["tests/"],
    digest: "sha256:3e67b802bd8bad1b57aa049e4b5eb7bba95b2c7f9788e87aef1aee750de1ddf5",
  });
  expect(evaluateCheck(root, undefined, options)).toMatchObject({
    ok: true,
    policySource: "head",
    config: { sourceRoots: ["src"], testRoots: ["tests"] },
  });
  fs.rmSync(path.join(root, "tests"), { recursive: true });
  add(root, "package.json", '{"workspaces":["tests"]}');
  commit(root);
  add(root, "tests/unit.ts");
  expect(evaluateCheck(root, undefined, options)).toMatchObject({
    ok: false,
    policySource: "base",
    configChangesAllowed: [],
    violations: [{ path: "tests/unit.ts", rule: "missing-src-tree" }],
  });
  const log = vi.spyOn(console, "log").mockImplementation(() => {});
  recordApproval(root);
  expect(log).toHaveBeenCalledWith("new root  tests/ (source+test)");
  const after = readApproval(root, "ts");
  expect(after?.paths).toEqual(before?.paths);
  expect(after?.digest).not.toBe(before?.digest);
  expect(after).toEqual(approvalFor([{ path: "tests/", base: "-", head: "source+test" }]));
  expect(evaluateCheck(root, undefined, options)).toMatchObject({
    ok: true,
    policySource: "head",
    config: { sourceRoots: ["src", "tests"], testRoots: ["tests"] },
  });
});

it.each([
  ["[ts]", "source+test", "test"],
  ['[ts]\ntest_roots=["tests"]', "source", "-"],
] as const)("compares only kinds left to inference by %s", (policy, base, head) => {
  const root = repo('[ts]\nsource_roots=["src","tests"]\ntest_roots=["tests"]');
  add(root, "tests/unit.ts");
  commit(root);
  add(root, "slop-guard.toml", policy);
  expect(changesToApprove(root, "HEAD").slice(1)).toEqual([{ path: "tests/", base, head }]);
});

it.each(["ignored", "empty", "emptied"])(
  "keeps approval identical in a fresh clone with an %s test directory",
  (state) => {
    const root = repo("[ts]");
    const dir = path.join(root, "tests");
    const file = "tests/test_a.ts";
    if (state === "ignored") add(root, ".gitignore", "tests/\n");
    if (state === "emptied") add(root, file);
    if (state !== "empty") commit(root);
    execFileSync("git", ["branch", "approval-base"], { cwd: root });
    if (state === "emptied") fs.unlinkSync(path.join(root, file));
    if (state === "ignored") add(root, file);
    if (state === "empty") fs.mkdirSync(dir);
    add(root, ".github/a", "x");
    const log = vi.spyOn(console, "log").mockImplementation(() => {});
    recordApproval(root, "approval-base");
    const paths = state === "emptied" ? [".github/a", "tests/"] : [".github/a"];
    expect(log.mock.calls.flat().slice(0, paths.length)).toEqual(
      state === "emptied"
        ? ["added  .github/a", "removed root  tests/ (test)"]
        : ["added  .github/a"],
    );
    expect(readApproval(root, "ts")?.paths).toEqual(paths);
    commit(root);
    expect(fs.existsSync(dir)).toBe(true);
    const run = capture();
    const check = (cwd: string, base: string) =>
      run(["check", cwd, "--base", base, "--protect-configs", "--json"]);
    const local = check(root, "approval-base");
    expect(local).toMatchObject({
      code: 0,
      json: { policy_source: "head", config_changes_allowed: paths },
    });
    const copy = cloneRepo(root);
    expect(fs.existsSync(path.join(copy, "tests"))).toBe(false);
    expect(check(copy, "origin/approval-base")).toEqual(local);
  },
);

it("infers workspace roots and retains base sources only while visible files remain", () => {
  const root = workspace();
  add(root, ".gitignore", "packages/*/tests/*.tmp\n");
  commit(root);
  fs.unlinkSync(path.join(root, "packages/a/src/a.ts"));
  fs.mkdirSync(path.join(root, "packages/empty"));
  add(root, "packages/ignored/tests/only.tmp");
  add(root, "packages/new/tests/keep.txt", "");
  expect(changesToApprove(root, "HEAD")).toEqual([
    { path: "packages/a/", base: "-", head: "source" },
    { path: "packages/a/src/", base: "source", head: "-" },
    { path: "packages/new/", base: "-", head: "source" },
    { path: "packages/new/tests/", base: "-", head: "test" },
  ]);
  execFileSync("git", ["add", "-f", "packages/ignored/tests/only.tmp"], { cwd: root });
  expect(changesToApprove(root, "HEAD")).toContainEqual({
    path: "packages/ignored/tests/",
    base: "-",
    head: "test",
  });
});

it("does not retain a base source through a linked ancestor", () => {
  const root = workspace();
  fs.renameSync(path.join(root, "packages/a"), path.join(root, "other"));
  fs.symlinkSync("../other", path.join(root, "packages/a"));
  expect(changesToApprove(root, "HEAD")).toContainEqual({
    path: "packages/a/src/",
    base: "source",
    head: "-",
  });
});

it("still scans files inside indexed submodules with and without a record", () => {
  const root = repo("[ts]");
  indexSubmodules(root, ["src/vendor", "tests"]);
  add(root, "src/vendor/a.ts", "export const v: any = 1;");
  add(root, "tests/test_a.ts");
  add(root, ".editorconfig", "root = true");
  const ordinary = evaluateCheck(root);
  expect(ordinary.discovered).toMatchObject({
    sourceTsFiles: ["src/a.ts", "src/vendor/a.ts"],
    testFiles: ["tests/test_a.ts"],
  });
  expect(ordinary.violations).toContainEqual(
    expect.objectContaining({ rule: "no-any-outside-shims", path: "src/vendor/a.ts" }),
  );
  recordApproval(root);
  expect(evaluateCheck(root)).toEqual(ordinary);
  const approved = evaluateCheck(root, undefined, options);
  expect(approved.policySource).toBe("head");
  expect(approved.configChangesAllowed).toEqual([".editorconfig"]);
  expect(approved.violations).toContainEqual(
    expect.objectContaining({ rule: "no-any-outside-shims", path: "src/vendor/a.ts" }),
  );
});
