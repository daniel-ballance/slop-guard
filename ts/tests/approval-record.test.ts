import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { expect, it } from "vitest";
import { approvalRows } from "../src/approval-blobs.ts";
import { approvalFor, matchesApproval } from "../src/approval-record.ts";
import { repo } from "./policy-repo.ts";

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

it("sorts by UTF-8 bytes and rejects manifest separators", () => {
  expect(approvalFor([row("🌻"), row("Ｚ")]).paths).toEqual(["Ｚ", "🌻"]);
  for (const file of ["a\nb", "a\tb"])
    expect(() => approvalFor([row(file)])).toThrow("tabs or newlines");
});

it("hashes working bytes, deleted blobs and link text relative to the checked directory", () => {
  const root = repo("[ts]");
  const src = path.join(root, "src");
  const git = (...args: string[]) =>
    execFileSync("git", args, { cwd: root, encoding: "utf8" }).trim();
  fs.writeFileSync(path.join(src, "a.ts"), "staged");
  git("add", ".");
  fs.writeFileSync(path.join(src, "a.ts"), "unstaged");
  fs.writeFileSync(path.join(src, "link-text"), "a.ts");
  fs.symlinkSync("a.ts", path.join(src, "link"));
  fs.unlinkSync(path.join(root, "slop-guard.toml"));
  const rows = approvalRows(src, "HEAD", ["a.ts", "link", "../slop-guard.toml"]);
  expect(rows).toEqual([
    {
      path: "a.ts",
      base: git("rev-parse", "HEAD:src/a.ts"),
      head: git("hash-object", "--", "src/a.ts"),
    },
    { path: "link", base: "-", head: git("hash-object", "--", "src/link-text") },
    { path: "../slop-guard.toml", base: git("rev-parse", "HEAD:slop-guard.toml"), head: "-" },
  ]);
  fs.chmodSync(path.join(src, "a.ts"), 0o755);
  expect(approvalRows(src, "HEAD", ["a.ts"])).toEqual(rows.slice(0, 1));
});
