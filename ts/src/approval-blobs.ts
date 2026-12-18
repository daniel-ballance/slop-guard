import fs from "node:fs";
import path from "node:path";
import { getGitPrefix, GitTrustError, runGit } from "./git.ts";

function treeEntries(repo: string, commit: string) {
  const result = runGit(repo, ["ls-tree", "-rtz", commit]);
  if (!result.ok) throw new GitTrustError("Failed to list base objects: " + result.stderr);
  const ids = new Map<string, string>();
  const submodules = new Set<string>();
  const files: string[] = [];
  for (const entry of result.stdout.split("\0")) {
    if (!entry) continue;
    const tab = entry.indexOf("\t");
    const [, type, id] = entry.slice(0, tab).split(" ");
    const name = entry.slice(tab + 1);
    if (!id) throw new GitTrustError("Missing base object ID for " + name);
    ids.set(name, id);
    if (type !== "tree") files.push(name);
    if (type === "commit") submodules.add(name);
  }
  return { ids, files, submodules };
}

function indexEntries(repo: string, baseModules: ReadonlySet<string>) {
  const result = runGit(repo, ["ls-files", "--stage", "-z"]);
  if (!result.ok) throw new GitTrustError("Failed to read the index: " + result.stderr);
  const ids = new Map<string, string>();
  const submodules = new Set<string>();
  for (const entry of result.stdout.split("\0")) {
    if (!entry) continue;
    const tab = entry.indexOf("\t");
    const [mode, id, stage] = entry.slice(0, tab).split(" ");
    const name = entry.slice(tab + 1);
    if (mode !== "160000" && !baseModules.has(name)) continue;
    if (!id || stage !== "0") throw new GitTrustError("Unresolved submodule entry: " + name);
    ids.set(name, id);
    if (mode === "160000") submodules.add(name);
  }
  return { ids, submodules };
}

function headBlob(repo: string, file: string) {
  let current = repo;
  for (const part of file.split("/")) {
    current = path.join(current, part);
    const stat = fs.lstatSync(current, { throwIfNoEntry: false });
    if (!stat) return "-";
    if (stat.isDirectory()) continue;
    if (current !== path.join(repo, file)) return "-";
    if (!stat.isFile() && !stat.isSymbolicLink())
      throw new GitTrustError("Expected a file or symbolic link: " + file);
    const result = stat.isSymbolicLink()
      ? runGit(repo, ["hash-object", "--stdin"], fs.readlinkSync(current, "buffer"))
      : runGit(repo, ["hash-object", "--", file]);
    if (!result.ok) throw new GitTrustError(`Failed to hash ${file}: ${result.stderr}`);
    return result.stdout.trim();
  }
  return "-";
}

export function approvalObjects(root: string, commit: string) {
  const prefix = getGitPrefix(root);
  const repo = path.resolve(root, path.posix.relative("/" + prefix, "/"));
  const base = treeEntries(repo, commit);
  const index = indexEntries(repo, base.submodules);
  const repoModules = new Set([...base.submodules, ...index.submodules]);
  const scope = prefix ? prefix + "/" : "";
  const scoped = (files: string[]) =>
    files.filter((file) => file.startsWith(scope)).map((file) => file.slice(scope.length));
  function row(file: string) {
    const name = path.posix.join(prefix, file);
    if (name.startsWith("../") || name === ".." || path.isAbsolute(name))
      throw new GitTrustError("Protected path outside repository: " + file);
    const head = repoModules.has(name) ? (index.ids.get(name) ?? "-") : headBlob(repo, name);
    return { path: file, base: base.ids.get(name) ?? "-", head };
  }
  return {
    files: scoped(base.files),
    repoModules,
    submodules: new Set(scoped([...index.submodules])),
    rows: (files: readonly string[]) => files.map(row),
  };
}
