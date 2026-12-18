import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { expect, it } from "vitest";
import { approvalObjects } from "../src/approval-blobs.ts";
import { approvalFor, matchesApproval, readApproval } from "../src/approval-record.ts";
import { gitDiffChangedPaths, gitDiffNames, gitDiffRenames } from "../src/git.ts";
import { evaluateCheck } from "../src/index.ts";
import { capture, mismatchMessage, recordApproval, repo } from "./policy-repo.ts";

it("matches the shared manifest digest for additions, modifications and deletions", () => {
  const record = approvalFor([
    { path: "z.lock", base: "120000:257cc5642cb1a054f08cc83f2d943e56fd3ebe99", head: "-" },
    { path: "a.toml", base: "-", head: "100644:3b18e512dba79e4c8300dd08aeb37f8e728b8dad" },
    {
      path: "dir/b.json",
      base: "100644:95d09f2b10159347eece71399a7e2e907ea3df4f",
      head: "100755:e69de29bb2d1d6434b8b29ae775ad8c2e48c5391",
    },
  ]);
  expect(record).toEqual({
    digest: "sha256:f7caa699a16ea44ea34bb7006c89248db3e0ac266a06c495b1bcd1a17cbe43b7",
    paths: ["a.toml", "dir/b.json", "z.lock"],
  });
  expect(matchesApproval(record, { ...record, paths: ["b", "dir/b.json", "z.lock"] }, [])).toBe(
    false,
  );
  expect(matchesApproval(record, { ...record, paths: ["a.toml"] }, [])).toBe(false);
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
      base: "100644:" + git(root, "rev-parse", "HEAD:src/a.ts"),
      head: "100644:" + git(root, "hash-object", "--", "src/a.ts"),
    },
    { path: "link", base: "-", head: "120000:" + git(root, "hash-object", "--", "src/link-text") },
    {
      path: "../slop-guard.toml",
      base: "100644:" + git(root, "rev-parse", "HEAD:slop-guard.toml"),
      head: "-",
    },
  ]);
  fs.chmodSync(path.join(src, "a.ts"), 0o755);
  expect(approvalObjects(src, "HEAD").rows(["a.ts"])).toEqual([
    { ...rows[0], head: "100755:" + git(root, "hash-object", "--", "src/a.ts") },
  ]);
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
    { path: file, base: "-", head: "160000:" + first },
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
    { path: file, base: "160000:" + first, head: "160000:" + second },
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
    { path: file, base: "160000:" + first, head: "-" },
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
    { path: file, base: "-", head: "120000:" + git(root, "hash-object", "--", "target") },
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
    "120000:" + git(root, "hash-object", "--", "target"),
  );
});

it.each(["inside", "outside"])(
  "keeps paths distinct through a linked checked root %s the repository",
  (location) => {
    const root = repo();
    const member = path.join(root, "packages/lib");
    fs.mkdirSync(path.join(member, "src"), { recursive: true });
    fs.writeFileSync(path.join(member, "src/a.ts"), "export {};");
    git(root, "add", ".");
    commitIndex(root);
    fs.writeFileSync(path.join(member, "slop-guard.toml"), "[ts]");
    fs.writeFileSync(path.join(member, "package.json"), "{}");
    fs.writeFileSync(path.join(root, "package.json"), '{"name":"root"}');
    const alias = path.join(location === "inside" ? root : repo(), "alias");
    fs.symlinkSync(member, alias);
    const paths = ["../../package.json", "package.json", "slop-guard.toml"];
    expect(evaluateCheck(alias, undefined, options).violations.map((f) => f.path)).toEqual(paths);
    recordApproval(alias);
    const approved = [...paths, "src/"];
    expect(readApproval(member, "ts")?.paths).toEqual(approved);
    expect(evaluateCheck(alias, undefined, options)).toMatchObject({
      ok: true,
      policySource: "head",
      configChangesAllowed: approved,
    });
    fs.writeFileSync(path.join(member, "package.json"), "{ }");
    expect(evaluateCheck(alias, undefined, options).policySource).toBe("base");
    fs.writeFileSync(path.join(member, "package.json"), "{}");
    fs.writeFileSync(path.join(root, "package.json"), "{ }");
    expect(evaluateCheck(member, undefined, options).policySource).toBe("base");
  },
);

it("binds mode-only changes but omits unchanged symbolic links from both diffs", () => {
  const root = repo('[ts]\nextra_protected_paths=["gates/"]');
  const tool = path.join(root, "gates/check");
  fs.mkdirSync(path.dirname(tool));
  fs.writeFileSync(tool, "run\n", { mode: 0o644 });
  fs.symlinkSync("./check", path.join(root, "gates/link"));
  git(root, "add", ".");
  commitIndex(root);
  fs.chmodSync(tool, 0o655);
  expect(evaluateCheck(root, undefined, options)).toMatchObject({ ok: true, policySource: "base" });
  const run = capture();
  expect(run(["approve", root, "--base", "HEAD"])).toMatchObject({
    code: 0,
    stdout: "No protected changes to approve.",
  });
  git(root, "update-index", "--assume-unchanged", "gates/check");
  fs.chmodSync(tool, 0o755);
  expect(evaluateCheck(root, undefined, options).violations.map((v) => v.path)).toEqual([
    "gates/check",
  ]);
  recordApproval(root);
  expect(console.log).toHaveBeenCalledWith("modified  gates/check");
  expect(evaluateCheck(root, undefined, options)).toMatchObject({
    ok: true,
    policySource: "head",
    configChangesAllowed: ["gates/check"],
  });
  fs.chmodSync(tool, 0o644);
  expect(evaluateCheck(root, undefined, options)).toMatchObject({ ok: true, policySource: "base" });
  fs.writeFileSync(tool, "update\n");
  recordApproval(root);
  fs.chmodSync(tool, 0o755);
  expect(evaluateCheck(root, undefined, options).violations.map((v) => v.path)).toEqual([
    "gates/check",
    "slop-guard.approval",
  ]);
});

it("uses index modes for regular files with core.fileMode disabled", () => {
  const root = repo("[ts]");
  git(root, "config", "core.fileMode", "false");
  const file = "slop-guard.toml";
  fs.chmodSync(path.join(root, file), 0o755);
  expect(evaluateCheck(root, undefined, options)).toMatchObject({ ok: true, policySource: "base" });
  expect(approvalObjects(root, "HEAD").rows([file])[0]?.head).toMatch(/^100644:/);
  git(root, "update-index", "--chmod=+x", file);
  fs.chmodSync(path.join(root, file), 0o644);
  expect(approvalObjects(root, "HEAD").rows([file])[0]?.head).toMatch(/^100755:/);
  expect(evaluateCheck(root, undefined, options).violations.map((v) => v.path)).toEqual([file]);
  fs.writeFileSync(path.join(root, ".editorconfig"), "", { mode: 0o755 });
  expect(approvalObjects(root, "HEAD").rows([".editorconfig"])[0]?.head).toMatch(/^100644:/);
});

it.each(["true", "false"])("binds a same-blob file to link swap with core.fileMode=%s", (mode) => {
  const root = repo('[ts]\nextra_protected_paths=["gates/"]');
  const file = "gates/check.sh";
  const tool = path.join(root, file);
  fs.mkdirSync(path.dirname(tool));
  fs.writeFileSync(tool, "./other.sh");
  fs.writeFileSync(path.join(root, "gates/other.sh"), "echo 1");
  git(root, "add", ".");
  commitIndex(root);
  git(root, "config", "core.fileMode", mode);
  fs.unlinkSync(tool);
  fs.symlinkSync("./other.sh", tool);
  const id = git(root, "rev-parse", "HEAD:" + file);
  expect(approvalObjects(root, "HEAD").rows([file])).toEqual([
    { path: file, base: "100644:" + id, head: "120000:" + id },
  ]);
  expect(evaluateCheck(root, undefined, options).violations.map((v) => v.path)).toEqual([file]);
  recordApproval(root);
  expect(evaluateCheck(root, undefined, options)).toMatchObject({ ok: true, policySource: "head" });
  git(root, "add", file);
  commitIndex(root);
  fs.unlinkSync(tool);
  fs.writeFileSync(tool, "./other.sh");
  expect(approvalObjects(root, "HEAD").rows([file])).toEqual([
    { path: file, base: "120000:" + id, head: "100644:" + id },
  ]);
  expect(evaluateCheck(root, undefined, options).violations.map((v) => v.path)).toEqual([
    file,
    "slop-guard.approval",
  ]);
});

it("binds a directory replaced by a submodule independently of its checkout", () => {
  const root = repo('[ts]\nextra_protected_paths=["gates/"]');
  const dir = "gates/sub";
  const file = dir + "/a.sh";
  fs.mkdirSync(path.join(root, dir), { recursive: true });
  fs.writeFileSync(path.join(root, file), "echo v1\n");
  git(root, "add", ".");
  const id = commitIndex(root);
  git(root, "rm", "-rfq", dir);
  git(root, "update-index", "--add", "--cacheinfo", "160000," + id + "," + dir);
  fs.mkdirSync(path.join(root, dir), { recursive: true });
  const rows = [
    { path: dir, base: "-", head: "160000:" + id },
    { path: file, base: "100644:" + git(root, "rev-parse", "HEAD:" + file), head: "-" },
  ];
  recordApproval(root);
  for (const text of [null, "echo v1\n", "echo v2\n"]) {
    if (text) fs.writeFileSync(path.join(root, file), text);
    expect(approvalObjects(root, "HEAD").rows([dir, file])).toEqual(rows);
    expect(evaluateCheck(root, undefined, options)).toMatchObject({
      ok: true,
      policySource: "head",
      configChangesAllowed: [dir, file],
    });
    recordApproval(root);
    expect(readApproval(root, "ts")).toEqual(approvalFor(rows));
  }
});

it.each(["removed", "staged", "gitlink", "symlink"])(
  "uses working bytes when a file replaces a submodule (%s)",
  (state) => {
    const root = repo('[ts]\nextra_protected_paths=["gates/"]');
    const file = "gates/mod";
    const target = path.join(root, file);
    const id = git(root, "rev-parse", "HEAD");
    git(root, "update-index", "--add", "--cacheinfo", "160000," + id + "," + file);
    commitIndex(root);
    if (state !== "gitlink") git(root, "update-index", "--force-remove", file);
    fs.mkdirSync(path.dirname(target));
    const replace = (bytes: string) => {
      fs.rmSync(target, { force: true });
      if (state === "symlink") fs.symlinkSync(bytes, target);
      else fs.writeFileSync(target, bytes);
    };
    replace("first");
    if (state === "staged") git(root, "add", file);
    recordApproval(root);
    expect(evaluateCheck(root, undefined, options)).toMatchObject({
      ok: true,
      policySource: "head",
      configChangesAllowed: [file],
    });
    replace("second");
    expect(evaluateCheck(root, undefined, options).violations.map((v) => v.path)).toEqual([
      file,
      "slop-guard.approval",
    ]);
  },
);

it("only reports unresolved index entries needed by the selected diff", () => {
  const root = repo('[ts]\nextra_protected_paths=["gates/"]');
  const id = git(root, "rev-parse", "HEAD");
  const conflict = (file: string) =>
    execFileSync("git", ["update-index", "--index-info"], {
      cwd: root,
      input: "160000 " + id + " 2\t" + file + "\n",
    });
  conflict("vendor/mod");
  const run = capture();
  const args = ["check", root, "--base", "HEAD"];
  expect(run(args).code).toBe(0);
  expect(run([...args, "--protect-configs"]).code).toBe(0);
  conflict("gates/mod");
  expect(run(args).code).toBe(0);
  for (const command of [["check", "--protect-configs"], ["approve"]]) {
    expect(run([...command, root, "--base", "HEAD"])).toMatchObject({
      code: 2,
      stderr: expect.stringContaining("gates/mod"),
    });
  }
});

it("never follows compiler inheritance inside an indexed submodule", () => {
  const root = repo("[ts]");
  const id = git(root, "rev-parse", "HEAD");
  git(root, "update-index", "--add", "--cacheinfo", "160000," + id + ",vendor/mod");
  fs.mkdirSync(path.join(root, "vendor/mod"), { recursive: true });
  fs.writeFileSync(path.join(root, "tsconfig.json"), '{"extends":"./vendor/mod/config.json"}');
  fs.writeFileSync(path.join(root, "vendor/mod/config.json"), "{ broken");
  recordApproval(root);
  expect(readApproval(root, "ts")?.paths).toEqual(["tsconfig.json", "vendor/mod"]);
});

it("does not treat a file inside a submodule as a surviving shim", () => {
  const root = repo('[ts]\nshim_paths=["src/shims"]');
  const dir = "src/shims";
  const file = dir + "/a.ts";
  fs.mkdirSync(path.join(root, dir));
  fs.writeFileSync(
    path.join(root, file),
    "/** SHIM(dep): old\n * Remove when: review-by: 2027-01-01\n */\nexport {};",
  );
  git(root, "add", ".");
  const id = commitIndex(root);
  git(root, "rm", "-rfq", dir);
  git(root, "update-index", "--add", "--cacheinfo", "160000," + id + "," + dir);
  fs.mkdirSync(path.join(root, dir));
  fs.writeFileSync(path.join(root, file), "export {};");
  expect(capture()(["approve", root, "--base", "HEAD"])).toMatchObject({
    code: 0,
    stdout: "No protected changes to approve.",
  });
});

it("selects repository and member changes despite diff.relative", () => {
  const root = repo();
  const member = path.join(root, "app");
  fs.mkdirSync(path.join(member, "src"), { recursive: true });
  fs.writeFileSync(path.join(member, "src/a.ts"), "export {};");
  fs.writeFileSync(path.join(member, "slop-guard.toml"), "[ts]");
  const paths = ["../package.json", ".editorconfig"];
  for (const file of paths) fs.writeFileSync(path.join(member, file), "{}");
  git(root, "add", ".");
  commitIndex(root);
  git(root, "config", "diff.relative", "true");
  for (const file of paths) fs.writeFileSync(path.join(member, file), "{ }");
  expect(evaluateCheck(member, undefined, options).violations.map((v) => v.path)).toEqual(paths);
  recordApproval(member);
  expect(readApproval(member, "ts")?.paths).toEqual(paths);
  expect(evaluateCheck(member, undefined, options)).toMatchObject({
    ok: true,
    policySource: "head",
    configChangesAllowed: paths,
  });
});

it("selects and binds changed gitlinks despite ignore = all in .gitmodules", () => {
  const root = repo('[ts]\nextra_protected_paths=["gates/"]');
  const file = "gates/mod";
  const revision = (id: string) =>
    git(root, "update-index", "--add", "--cacheinfo", "160000," + id + "," + file);
  fs.writeFileSync(
    path.join(root, ".gitmodules"),
    '[submodule "gate"]\npath = gates/mod\nignore = all\n',
  );
  git(root, "add", ".gitmodules");
  const first = commitIndex(root);
  revision(first);
  const base = commitIndex(root);
  fs.mkdirSync(path.join(root, file), { recursive: true });
  revision(base);
  expect(git(root, "diff", "--name-only", base)).toBe("");
  expect(gitDiffChangedPaths(root, base).scoped).toEqual([file]);
  expect(evaluateCheck(root, undefined, options).violations.map((v) => v.path)).toEqual([file]);
  recordApproval(root);
  expect(readApproval(root, "ts")).toEqual(
    approvalFor([{ path: file, base: "160000:" + first, head: "160000:" + base }]),
  );
  expect(evaluateCheck(root, undefined, options)).toMatchObject({
    ok: true,
    policySource: "head",
    configChangesAllowed: [file],
  });
  revision(git(root, "rev-parse", "HEAD^^"));
  expect(evaluateCheck(root, undefined, options).violations.map((v) => v.path)).toEqual([
    file,
    "slop-guard.approval",
  ]);
});

it("keeps rename detection independent of repository diff limits and ordering", () => {
  const root = repo("[ts]");
  const names = ["one", "two"];
  for (const name of names) fs.writeFileSync(path.join(root, name), (name + "\n").repeat(10));
  git(root, "add", ".");
  const base = commitIndex(root);
  for (const name of names) {
    git(root, "mv", name, "moved-" + name);
    fs.appendFileSync(path.join(root, "moved-" + name), "extra\n");
  }
  git(root, "config", "diff.renameLimit", "1");
  const renames = new Map(names.map((name) => ["moved-" + name, name]));
  expect(gitDiffRenames(root, base)).toEqual(renames);
  const selected = gitDiffNames(root, base);
  const order = path.join(root, ".git", "order");
  fs.writeFileSync(order, "moved-two\ntwo\n");
  git(root, "config", "diff.orderFile", order);
  expect(git(root, "diff", "--no-renames", "--name-only", base).split("\n")).not.toEqual(selected);
  expect(gitDiffNames(root, base)).toEqual(selected);
  expect([...gitDiffRenames(root, base)]).toEqual([...renames]);
  git(root, "config", "diff.orderFile", "unavailable");
  expect(gitDiffNames(root, base)).toEqual(selected);
  expect(gitDiffRenames(root, base)).toEqual(renames);
  expect(evaluateCheck(root, undefined, options).ok).toBe(true);
});

it.each(["120000", "160000"])(
  "ignores index mode %s for a regular file with core.fileMode disabled",
  (mode) => {
    const root = repo('[ts]\nextra_protected_paths=["gates/"]');
    const file = "gates/entry";
    const id = git(root, "rev-parse", mode === "160000" ? "HEAD" : "HEAD:src/a.ts");
    git(root, "update-index", "--add", "--cacheinfo", mode + "," + id + "," + file);
    commitIndex(root);
    git(root, "config", "core.fileMode", "false");
    fs.mkdirSync(path.join(root, "gates"));
    fs.writeFileSync(path.join(root, file), "run", { mode: 0o755 });
    const head = "100644:" + git(root, "hash-object", "--", file);
    recordApproval(root);
    expect(readApproval(root, "ts")).toEqual(
      approvalFor([{ path: file, base: mode + ":" + id, head }]),
    );
    fs.chmodSync(path.join(root, file), 0o644);
    expect(evaluateCheck(root, undefined, options)).toMatchObject({
      ok: true,
      policySource: "head",
      configChangesAllowed: [file],
    });
  },
);

function conflictedFile(fileMode: boolean) {
  const root = repo("[ts]");
  const file = ".github/a";
  const target = path.join(root, file);
  fs.mkdirSync(path.dirname(target));
  fs.writeFileSync(target, "base");
  git(root, "add", file);
  commitIndex(root);
  git(root, "config", "core.fileMode", String(fileMode));
  fs.writeFileSync(target, "working tree");
  git(root, "rm", "--cached", "-f", file);
  const id = git(root, "rev-parse", "HEAD:" + file);
  const stages = [
    id,
    git(root, "rev-parse", "HEAD:src/a.ts"),
    git(root, "rev-parse", "HEAD:slop-guard.toml"),
  ];
  execFileSync("git", ["update-index", "--index-info"], {
    cwd: root,
    input: stages.map((blob, i) => `100644 ${blob} ${String(i + 1)}\t${file}\n`).join(""),
  });
  return { root, file, target, base: "100644:" + id };
}

it("binds the working file despite unmerged stages when file mode comes from disk", () => {
  const { root, file, target, base } = conflictedFile(true);
  const run = capture();
  const args = ["check", root, "--base", "HEAD", "--protect-configs"];
  expect(run(args)).toMatchObject({ code: 1, stdout: expect.stringContaining(file) });
  recordApproval(root);
  const head = "100644:" + git(root, "hash-object", "--", file);
  expect(readApproval(root, "ts")).toEqual(approvalFor([{ path: file, base, head }]));
  expect(run(args)).toMatchObject({ code: 0, stderr: expect.stringContaining(file) });
  fs.writeFileSync(target, "another change");
  expect(run(args)).toMatchObject({
    code: 1,
    stdout: expect.stringContaining(mismatchMessage),
  });
});

it("requires a resolved index mode for a regular file with core.fileMode disabled", () => {
  const { root, file } = conflictedFile(false);
  const run = capture();
  for (const command of [["check", "--protect-configs"], ["approve"]]) {
    expect(run([...command, root, "--base", "HEAD"])).toMatchObject({
      code: 2,
      stderr: expect.stringContaining("Unresolved index entry: " + file),
    });
  }
  expect(readApproval(root, "ts")).toBeNull();
});

it.each([true, false])("uses link text despite unmerged stages with core.fileMode=%s", (mode) => {
  const { root, file, target, base } = conflictedFile(mode);
  fs.unlinkSync(target);
  fs.symlinkSync("../src/a.ts", target);
  const id = execFileSync("git", ["hash-object", "--stdin"], {
    cwd: root,
    input: "../src/a.ts",
    encoding: "utf8",
  }).trim();
  recordApproval(root);
  expect(readApproval(root, "ts")).toEqual(
    approvalFor([{ path: file, base, head: "120000:" + id }]),
  );
  expect(evaluateCheck(root, undefined, options).policySource).toBe("head");
  fs.unlinkSync(target);
  fs.symlinkSync("../src/./a.ts", target);
  expect(evaluateCheck(root, undefined, options).policySource).toBe("base");
});

it.each(["absent", "directory"])(
  "requires resolved stages when a protected file is replaced or missing (%s)",
  (state) => {
    const { root, file, target } = conflictedFile(true);
    fs.unlinkSync(target);
    if (state === "directory") fs.mkdirSync(target);
    const run = capture();
    for (const command of [["check", "--protect-configs"], ["approve"]]) {
      expect(run([...command, root, "--base", "HEAD"])).toMatchObject({
        code: 2,
        stderr: expect.stringContaining("Unresolved index entry: " + file),
      });
    }
    expect(readApproval(root, "ts")).toBeNull();
  },
);
