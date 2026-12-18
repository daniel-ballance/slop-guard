import fs from "node:fs";
import path from "node:path";
import { DEPENDENCY_SEGMENTS } from "./config-defaults.ts";
import { isUnderAny, type SlopGuardConfig } from "./config.ts";
import {
  getGitPrefix,
  gitDiffNames,
  GitTrustError,
  isGitRepo,
  listGitTreeFiles,
  runGit,
} from "./git.ts";

const caches = new Set(["node_modules", "venv", ".venv", ".hg", ".stryker-tmp", "coverage"]);

function names(root: string, args: string[], input?: string) {
  const res = runGit(root, args, input);
  if (!res.ok) throw new GitTrustError("Cannot determine repository visibility: " + res.stderr);
  return res.stdout.split("\0").slice(0, -1);
}

function directories(files: Iterable<string>) {
  const result = new Set<string>();
  for (const file of files) {
    let dir = path.posix.dirname(file);
    while (dir !== "." && !result.has(dir)) {
      result.add(dir);
      dir = path.posix.dirname(dir);
    }
  }
  return result;
}

function matches(root: string) {
  const ignored = names(root, [
    "ls-files",
    "--others",
    "--ignored",
    "--directory",
    "--exclude-per-directory=.gitignore",
    "--exclude=node_modules/",
    "-z",
  ]);
  const queries = ignored.flatMap((p) =>
    p.endsWith("/") && !p.split("/").includes("node_modules")
      ? [p.slice(0, -1), p + ".gitignore"]
      : [],
  );
  const results = new Map<string, string>();
  if (!queries.length) return results;
  const fields = names(
    root,
    ["check-ignore", "--no-index", "-v", "-z", "--stdin"],
    queries.join("\0") + "\0",
  );
  for (let i = 0; i < fields.length; i += 4) {
    const source = fields[i],
      pattern = fields[i + 2],
      file = fields[i + 3];
    if (
      source &&
      file &&
      pattern &&
      !pattern.startsWith("!") &&
      path.posix.basename(source) === ".gitignore"
    )
      results.set(file, source);
  }
  return results;
}

function skipDirectory(
  file: string,
  tracked: Set<string>,
  ignored: Map<string, string>,
  trusted: (source: string) => boolean,
) {
  if (tracked.has(file)) return false;
  if (caches.has(path.posix.basename(file))) return true;
  const source = ignored.get(file);
  const own = file + "/.gitignore";
  return !!(source && trusted(source)) || ignored.get(own) === own;
}

export function diskVisibility(root: string, base: string | null, approved = false) {
  if (!isGitRepo(root)) return null;
  const prefix = getGitPrefix(root);
  const repo = path.resolve(
    root,
    ...prefix
      .split("/")
      .filter(Boolean)
      .map(() => ".."),
  );
  const baseFiles = new Set(base ? listGitTreeFiles(repo, base) : []);
  const files = new Set([...baseFiles, ...names(repo, ["ls-files", "--cached", "-z"])]);
  const tracked = directories(files);
  const changed = new Set(base ? gitDiffNames(repo, base) : []);
  const ignoreFiles = [...tracked]
    .filter((dir) => !prefix || dir.startsWith(prefix + "/"))
    .map((dir) => dir + "/.gitignore")
    .filter((file) => files.has(file) || fs.existsSync(path.join(repo, file)))
    .map((file) => path.posix.relative(prefix, file));
  const protectedRules = new Set(
    [".gitignore", ...ignoreFiles].map((file) => path.posix.join(prefix, file)),
  );
  const trusted = (source: string) =>
    !base ||
    (approved && protectedRules.has(source)) ||
    (baseFiles.has(source) && !changed.has(source));
  const ignored = matches(repo);
  const skipped = (file: string) => {
    let current = files.has(file) ? path.posix.dirname(file) : file;
    while (current !== ".") {
      if (skipDirectory(current, tracked, ignored, trusted)) return true;
      current = path.posix.dirname(current);
    }
    return false;
  };
  const scoped = (file: string) => skipped(path.posix.join(prefix, file));
  return { scoped, skipped, ignoreFiles };
}

export type Visibility = NonNullable<ReturnType<typeof diskVisibility>>;

export function diskExclusions(
  root: string,
  config: SlopGuardConfig,
  visibility = diskVisibility(root, config.policySha),
) {
  return (rel: string): boolean => {
    const parts = rel.split("/");
    if (parts.includes(".git") || isUnderAny(rel, config.excludePaths)) return true;
    return visibility
      ? visibility.scoped(rel)
      : parts.some((segment) => DEPENDENCY_SEGMENTS.has(segment));
  };
}

export function approvalRootFiles(
  root: string,
  visibility: Visibility | null,
  submodules: ReadonlySet<string>,
) {
  const candidates = new Set(
    names(root, ["ls-files", "--cached", "--others", "--exclude-per-directory=.gitignore", "-z"]),
  );
  const parents = directories(candidates);
  const pending = [""];
  const files = [...submodules];
  for (const dir of pending) {
    for (const entry of fs.readdirSync(path.join(root, dir), { withFileTypes: true })) {
      const file = path.posix.join(dir, entry.name);
      if (submodules.has(file) || visibility?.scoped(file)) continue;
      if (entry.isDirectory() && parents.has(file)) pending.push(file);
      if ((entry.isFile() || entry.isSymbolicLink()) && candidates.has(file)) files.push(file);
    }
  }
  return files;
}
