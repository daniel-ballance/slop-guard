import fs from "node:fs";
import path from "node:path";
import { getGitPrefix, GitTrustError, runGit } from "./git.ts";

function baseBlobs(repo: string, commit: string) {
  const result = runGit(repo, ["ls-tree", "-rz", commit]);
  if (!result.ok) throw new GitTrustError("Failed to list base blobs: " + result.stderr);
  const blobs = new Map<string, string>();
  for (const entry of result.stdout.split("\0")) {
    const tab = entry.indexOf("\t");
    const [, type, id] = entry.slice(0, tab).split(" ");
    if (type === "blob" && id) blobs.set(entry.slice(tab + 1), id);
  }
  return blobs;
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

export function approvalRows(root: string, commit: string, files: readonly string[]) {
  if (!files.length) return [];
  const prefix = getGitPrefix(root);
  const repo = path.resolve(root, path.posix.relative("/" + prefix, "/"));
  const blobs = baseBlobs(repo, commit);
  return files.map((file) => {
    const name = path.posix.join(prefix, file);
    if (name.startsWith("../") || name === ".." || path.isAbsolute(name))
      throw new GitTrustError("Protected path outside repository: " + file);
    return { path: file, base: blobs.get(name) ?? "-", head: headBlob(repo, name) };
  });
}
