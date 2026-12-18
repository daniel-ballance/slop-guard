import fs from "node:fs";
import path from "node:path";
import { getGitPrefix, GitTrustError, runGit } from "./git.ts";

function treeEntries(repo: string, commit: string) {
  const result = runGit(repo, ["ls-tree", "-rz", commit]);
  if (!result.ok) throw new GitTrustError("Failed to list base objects: " + result.stderr);
  const entries = new Map<string, string>();
  const submodules = new Set<string>();
  for (const entry of result.stdout.split("\0")) {
    if (!entry) continue;
    const tab = entry.indexOf("\t");
    const [mode, type, id] = entry.slice(0, tab).split(" ");
    const name = entry.slice(tab + 1);
    if (!mode || !id) throw new GitTrustError("Missing base entry for " + name);
    entries.set(name, mode + ":" + id);
    if (type === "commit") submodules.add(name);
  }
  return { entries, submodules };
}

function indexEntries(repo: string) {
  const result = runGit(repo, ["ls-files", "--stage", "-z"]);
  if (!result.ok) throw new GitTrustError("Failed to read the index: " + result.stderr);
  const config = runGit(repo, [
    "config",
    "--type=bool",
    "--default=true",
    "--get",
    "core.fileMode",
  ]);
  if (!config.ok) throw new GitTrustError("Failed to read core.fileMode: " + config.stderr);
  const fileMode = config.stdout.trim() === "true";
  const executable = new Set<string>();
  const submodules = new Map<string, string>();
  const conflicts = new Set<string>();
  for (const entry of result.stdout.split("\0")) {
    if (!entry) continue;
    const tab = entry.indexOf("\t");
    const [mode, id, stage] = entry.slice(0, tab).split(" ");
    const name = entry.slice(tab + 1);
    if (!id || stage !== "0") conflicts.add(name);
    if (mode === "160000" && id) submodules.set(name, mode + ":" + id);
    if (mode === "100755") executable.add(name);
  }
  return { submodules, conflicts, fileMode, executable };
}

type Index = ReturnType<typeof indexEntries>;

function checkResolved(index: Index, file: string) {
  if (index.conflicts.has(file)) throw new GitTrustError("Unresolved index entry: " + file);
}

function workingMode(file: string, stat: fs.Stats, index: Index) {
  if (stat.isSymbolicLink()) return "120000";
  if (!index.fileMode) checkResolved(index, file);
  const executable = index.fileMode ? Boolean(stat.mode & 0o100) : index.executable.has(file);
  return executable ? "100755" : "100644";
}

function fileEntry(repo: string, file: string, stat: fs.Stats, index: Index) {
  const mode = workingMode(file, stat, index);
  const result =
    mode === "120000"
      ? runGit(repo, ["hash-object", "--stdin"], fs.readlinkSync(path.join(repo, file), "buffer"))
      : runGit(repo, ["hash-object", "--", file]);
  if (!result.ok) throw new GitTrustError(`Failed to hash ${file}: ${result.stderr}`);
  return mode + ":" + result.stdout.trim();
}

function headEntry(repo: string, file: string, index: Index) {
  let current = "";
  for (const part of file.split("/")) {
    current = path.posix.join(current, part);
    if (current !== file && index.submodules.has(current)) {
      checkResolved(index, current);
      return "-";
    }
    const stat = fs.lstatSync(path.join(repo, current), { throwIfNoEntry: false });
    if (!stat) break;
    if (current === file && (stat.isFile() || stat.isSymbolicLink()))
      return fileEntry(repo, file, stat, index);
    if (stat.isSymbolicLink()) return "-";
    if (!stat.isDirectory()) break;
  }
  checkResolved(index, file);
  return index.submodules.get(file) ?? "-";
}

export function approvalObjects(root: string, commit: string) {
  const prefix = getGitPrefix(root);
  const repo = path.resolve(root, path.posix.relative("/" + prefix, "/"));
  const base = treeEntries(repo, commit);
  const index = indexEntries(repo);
  const repoModules = new Set([...base.submodules, ...index.submodules.keys()]);
  const scope = prefix ? prefix + "/" : "";
  const scoped = (files: string[]) =>
    files.filter((file) => file.startsWith(scope)).map((file) => file.slice(scope.length));
  function row(file: string) {
    const name = path.posix.join(prefix, file);
    if (name.startsWith("../") || name === ".." || path.isAbsolute(name))
      throw new GitTrustError("Protected path outside repository: " + file);
    const head = headEntry(repo, name, index);
    return { path: file, base: base.entries.get(name) ?? "-", head };
  }
  return {
    files: scoped([...base.entries.keys()]),
    repoModules,
    submodules: new Set(scoped([...index.submodules.keys()])),
    rows: (files: readonly string[]) => files.map(row),
  };
}
