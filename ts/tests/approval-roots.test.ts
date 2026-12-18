import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { expect, it, vi } from "vitest";
import { approvalFor, readApproval } from "../src/approval-record.ts";
import { approve } from "../src/approve.ts";
import { evaluateCheck } from "../src/index.ts";
import { capture, commit, recordApproval, repo } from "./policy-repo.ts";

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
    "new root  packages/sneaky/",
    "new root  packages/sneaky/tests/",
    "new root  tests/",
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

it.each(["tests", "packages/new/src"])(
  "approves only a new root %s until another appears",
  (dir) => {
    const root = workspace();
    add(root, dir + "/one.ts");
    expect(evaluateCheck(root, undefined, options).violations).toMatchObject([
      { path: dir + "/one.ts", rule: "missing-src-tree" },
    ]);
    const out = vi.spyOn(console, "log").mockImplementation(() => {});
    recordApproval(root);
    expect(out).toHaveBeenCalledWith("new root  " + dir + "/");
    expect(out).toHaveBeenCalledWith(
      expect.stringMatching(/ diff --no-relative --ignore-submodules=none HEAD --$/),
    );
    expect(readApproval(root, "ts")).toEqual(
      approvalFor([{ path: dir + "/", base: "-", head: "root" }]),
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
  },
);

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
  recordApproval(root);
  expect(readApproval(root, "ts")?.paths).toEqual(["slop-guard.toml", "test/", "tests/"]);
  expect(evaluateCheck(root, undefined, options).policySource).toBe("head");
});

it("keeps indexed submodule checkouts out of workspace and test root inference", () => {
  const root = workspace();
  const sha = execFileSync("git", ["rev-parse", "HEAD"], { cwd: root, encoding: "utf8" }).trim();
  for (const dir of ["packages/sub", "tests", "packages/a/test"]) {
    execFileSync("git", ["update-index", "--add", "--cacheinfo", "160000," + sha + "," + dir], {
      cwd: root,
    });
  }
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
