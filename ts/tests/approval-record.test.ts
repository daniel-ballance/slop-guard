import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { expect, it } from "vitest";
import { approvalObjects } from "../src/approval-blobs.ts";
import { approvalFor, matchesApproval, readApproval } from "../src/approval-record.ts";
import { evaluateCheck } from "../src/index.ts";
import { capture, recordApproval, repo } from "./policy-repo.ts";

it("matches the shared manifest digest for additions, modifications and deletions", () => {
  const record = approvalFor([
    { path: "z.lock", base: "257cc5642cb1a054f08cc83f2d943e56fd3ebe99", head: "-" },
    { path: "a.toml", base: "-", head: "3b18e512dba79e4c8300dd08aeb37f8e728b8dad" },
    {
      path: "dir/b.json",
      base: "95d09f2b10159347eece71399a7e2e907ea3df4f",
      head: "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391",
    },
  ]);
  expect(record).toEqual({
    digest: "sha256:eec7adecaac2643cf47f50f69d31a89a645ab7b45fdf00c979bef57583e61602",
    paths: ["a.toml", "dir/b.json", "z.lock"],
  });
  expect(matchesApproval(record, { ...record, paths: ["b", "dir/b.json", "z.lock"] })).toBe(false);
  expect(matchesApproval(record, { ...record, paths: ["a.toml"] })).toBe(false);
});

const row = (file: string) => ({ path: file, base: "-", head: "abc" });

it("sorts by UTF-8 bytes and rejects ASCII controls", () => {
  expect(approvalFor([row("🌻"), row("Ｚ")]).paths).toEqual(["Ｚ", "🌻"]);
  for (const file of ["a\nb", "a\tb", "a\0b", "a\rb", "a\x1fb", "a\x7fb"])
    expect(() => approvalFor([row(file)])).toThrow("ASCII control");
});

it("hashes working bytes, deleted blobs and link text relative to the checked directory", () => {
  const root = repo("[ts]");
  const src = path.join(root, "src");
  fs.writeFileSync(path.join(src, "a.ts"), "staged");
  git(root, "add", ".");
  fs.writeFileSync(path.join(src, "a.ts"), "unstaged");
  fs.writeFileSync(path.join(src, "link-text"), "a.ts");
  fs.symlinkSync("a.ts", path.join(src, "link"));
  fs.unlinkSync(path.join(root, "slop-guard.toml"));
  const rows = approvalObjects(src, "HEAD").rows(["a.ts", "link", "../slop-guard.toml"]);
  expect(rows).toEqual([
    {
      path: "a.ts",
      base: git(root, "rev-parse", "HEAD:src/a.ts"),
      head: git(root, "hash-object", "--", "src/a.ts"),
    },
    { path: "link", base: "-", head: git(root, "hash-object", "--", "src/link-text") },
    { path: "../slop-guard.toml", base: git(root, "rev-parse", "HEAD:slop-guard.toml"), head: "-" },
  ]);
  fs.chmodSync(path.join(src, "a.ts"), 0o755);
  expect(approvalObjects(src, "HEAD").rows(["a.ts"])).toEqual(rows.slice(0, 1));
});

const options = { baseRef: "HEAD", protectConfigs: true };

function git(root: string, ...args: string[]) {
  return execFileSync("git", args, { cwd: root, encoding: "utf8" }).trim();
}

function commitIndex(root: string) {
  git(root, "-c", "user.name=Test", "-c", "user.email=", "commit", "-qm", "update");
  return git(root, "rev-parse", "HEAD");
}

it.each(["text", "filter=strip"])("compares Git object IDs with %s conversion", (attribute) => {
  const root = repo("[ts]");
  const pkg = path.join(root, "package.json");
  fs.writeFileSync(path.join(root, ".gitattributes"), "*.json " + attribute + "\n");
  git(root, "config", "filter.strip.clean", "tr -d ' '");
  fs.writeFileSync(pkg, "{}\n");
  git(root, "add", ".");
  commitIndex(root);
  fs.writeFileSync(pkg, attribute === "text" ? "{}\r\n" : "{ }\n");
  expect(evaluateCheck(root, undefined, options)).toMatchObject({ ok: true, policySource: "base" });
  const run = capture();
  expect(run(["approve", root, "--base", "HEAD"])).toMatchObject({
    code: 0,
    stdout: "No protected changes to approve.",
  });
  fs.writeFileSync(path.join(root, "slop-guard.toml"), "[ts]\n");
  recordApproval(root);
  expect(readApproval(root, "ts")?.paths).toEqual(["slop-guard.toml"]);
  fs.writeFileSync(pkg, "{}\n");
  expect(evaluateCheck(root, undefined, options)).toMatchObject({ ok: true, policySource: "head" });
  fs.writeFileSync(pkg, '{"name":"new"}\n');
  expect(evaluateCheck(root, undefined, options).policySource).toBe("base");
});

it("binds submodule additions, updates and deletions to the commit in the index", () => {
  const root = repo('[ts]\nextra_protected_paths=["gates/"]');
  const file = "gates/module";
  const revision = (id: string) =>
    git(root, "update-index", "--add", "--cacheinfo", "160000," + id + "," + file);
  const first = git(root, "rev-parse", "HEAD");
  revision(first);
  expect(approvalObjects(root, "HEAD").rows([file])).toEqual([
    { path: file, base: "-", head: first },
  ]);
  const second = commitIndex(root);
  fs.mkdirSync(path.join(root, file), { recursive: true });
  fs.writeFileSync(path.join(root, file, "local"), "not a superproject file");
  expect(evaluateCheck(root, undefined, options)).toMatchObject({
    ok: true,
    policySource: "base",
    configChangesAllowed: [],
  });
  revision(second);
  expect(approvalObjects(root, "HEAD").rows([file])).toEqual([
    { path: file, base: first, head: second },
  ]);
  recordApproval(root);
  expect(evaluateCheck(root, undefined, options)).toMatchObject({
    ok: true,
    policySource: "head",
    configChangesAllowed: [file],
  });
  const third = commitIndex(root);
  revision(third);
  const changed = evaluateCheck(root, undefined, { ...options, baseRef: second });
  expect(changed.violations.map((f) => f.path)).toEqual([file, "slop-guard.approval"]);
  fs.rmSync(path.join(root, file), { recursive: true });
  git(root, "update-index", "--force-remove", file);
  expect(approvalObjects(root, second).rows([file])).toEqual([
    { path: file, base: first, head: "-" },
  ]);
});

it("hashes raw link bytes without normalizing or following linked directories", () => {
  const root = repo('[ts]\nextra_protected_paths=["gates/","gates/link/nested/"]');
  fs.mkdirSync(path.join(root, "gates"));
  fs.mkdirSync(path.join(root, "real/nested"), { recursive: true });
  fs.writeFileSync(path.join(root, "real/nested/child"), "content");
  const file = "gates/link";
  const link = path.join(root, file);
  const target = Buffer.from("../real//./");
  fs.symlinkSync(target, link);
  fs.writeFileSync(path.join(root, "target"), target);
  expect(approvalObjects(root, "HEAD").rows([file, "gates/link/nested/child"])).toEqual([
    { path: file, base: "-", head: git(root, "hash-object", "--", "target") },
    { path: "gates/link/nested/child", base: "-", head: "-" },
  ]);
  recordApproval(root);
  expect(readApproval(root, "ts")?.paths).toEqual([file]);
  fs.unlinkSync(link);
  fs.symlinkSync("../real", link);
  expect(evaluateCheck(root, undefined, options).policySource).toBe("base");
  fs.unlinkSync(link);
  const bytes = Buffer.from([46, 47, 255]);
  fs.symlinkSync(bytes, link);
  fs.writeFileSync(path.join(root, "target"), bytes);
  expect(approvalObjects(root, "HEAD").rows([file])[0]?.head).toBe(
    git(root, "hash-object", "--", "target"),
  );
});

it("keeps repository and member names distinct through a linked checked root", () => {
  const root = repo();
  const member = path.join(root, "packages/lib");
  fs.mkdirSync(path.join(member, "src"), { recursive: true });
  fs.writeFileSync(path.join(member, "src/a.ts"), "export {};");
  git(root, "add", ".");
  commitIndex(root);
  fs.writeFileSync(path.join(member, "slop-guard.toml"), "[ts]");
  fs.writeFileSync(path.join(member, "package.json"), "{}");
  fs.writeFileSync(path.join(root, "package.json"), '{"name":"root"}');
  const alias = path.join(repo(), "alias");
  fs.symlinkSync(member, alias);
  const paths = ["../../package.json", "package.json", "slop-guard.toml"];
  expect(evaluateCheck(alias, undefined, options).violations.map((f) => f.path)).toEqual(paths);
  recordApproval(alias);
  expect(readApproval(member, "ts")?.paths).toEqual(paths);
  expect(evaluateCheck(alias, undefined, options)).toMatchObject({
    ok: true,
    policySource: "head",
    configChangesAllowed: paths,
  });
  fs.writeFileSync(path.join(member, "package.json"), "{ }");
  expect(evaluateCheck(alias, undefined, options).policySource).toBe("base");
  fs.writeFileSync(path.join(member, "package.json"), "{}");
  fs.writeFileSync(path.join(root, "package.json"), "{ }");
  expect(evaluateCheck(member, undefined, options).policySource).toBe("base");
});

it("omits mode-only changes and unchanged symbolic links from both diffs", () => {
  const root = repo('[ts]\nextra_protected_paths=["gates/"]');
  const tool = path.join(root, "gates/check");
  fs.mkdirSync(path.dirname(tool));
  fs.writeFileSync(tool, "run\n", { mode: 0o644 });
  fs.symlinkSync("./check", path.join(root, "gates/link"));
  git(root, "add", ".");
  commitIndex(root);
  fs.chmodSync(tool, 0o755);
  expect(evaluateCheck(root, undefined, options)).toMatchObject({ ok: true, policySource: "base" });
  expect(capture()(["approve", root, "--base", "HEAD"])).toMatchObject({
    code: 0,
    stdout: "No protected changes to approve.",
  });
});
