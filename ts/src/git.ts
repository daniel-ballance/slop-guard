/**
 * Hardened NUL-delimited Git helpers blocking embedded bare-repo/fsmonitor execution.
 */

import { devNull } from "node:os";
import { execFileSync } from "node:child_process";

/**
 * Raised when a required git ref, merge-base, or repository invariant fails.
 */
export class GitTrustError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "GitTrustError";
  }
}

interface ExecResult {
  readonly ok: boolean;
  readonly stdout: string;
  readonly stderr: string;
}

const HARDENED_GIT_FLAGS: readonly string[] = [
  "-c",
  "core.fsmonitor=false",
  "-c",
  "safe.bareRepository=explicit",
  "-c",
  "core.hooksPath=/dev/null",
  "-c",
  "core.sshCommand=false",
  "-c",
  "core.excludesFile=" + devNull,
];

export function runGit(root: string, args: readonly string[], input?: string | Buffer): ExecResult {
  try {
    const stdout = execFileSync("git", [...HARDENED_GIT_FLAGS, ...args], {
      cwd: root,
      encoding: "utf8",
      maxBuffer: 64 * 1024 * 1024,
      env: {
        ...process.env,
        GIT_CONFIG_NOSYSTEM: "1",
        GIT_CONFIG_GLOBAL: devNull,
        GIT_OPTIONAL_LOCKS: "0",
      },
      input,
      stdio: ["pipe", "pipe", "pipe"],
    });
    return { ok: true, stdout, stderr: "" };
  } catch (error: unknown) {
    if (
      args[0] === "check-ignore" &&
      error instanceof Error &&
      "status" in error &&
      error.status === 1
    )
      return { ok: true, stdout: "", stderr: "" };
    const errObj =
      typeof error === "object" && error !== null
        ? (error as { stderr?: unknown; message?: unknown })
        : {};
    const stderr =
      typeof errObj.stderr === "string"
        ? errObj.stderr
        : typeof errObj.message === "string"
          ? errObj.message
          : "git execution failed";
    return { ok: false, stdout: "", stderr: stderr.trim() };
  }
}

/**
 * Return true if `root` is inside a git work tree.
 */
export function isGitRepo(root: string): boolean {
  const res = runGit(root, ["rev-parse", "--is-inside-work-tree"]);
  return res.ok && res.stdout.trim() === "true";
}

/**
 * Resolve a ref to a verified full commit SHA, throwing GitTrustError on failure.
 */
export function revParseCommit(root: string, ref: string): string {
  const trimmed = ref.trim();
  if (trimmed.length === 0 || trimmed.startsWith("-")) {
    throw new GitTrustError(`Invalid git ref: ${JSON.stringify(ref)}`);
  }
  const res = runGit(root, ["rev-parse", "--verify", "--end-of-options", `${trimmed}^{commit}`]);
  if (!res.ok) {
    throw new GitTrustError(
      `Unable to resolve git commit ref ${JSON.stringify(ref)}: ${res.stderr}`,
    );
  }
  return res.stdout.trim();
}

/**
 * Compute merge-base between `baseRef` and `HEAD`, throwing strictly on shallow/missing history.
 */
export function resolveMergeBase(root: string, baseRef: string): string {
  const baseCommit = revParseCommit(root, baseRef);
  const headCommit = revParseCommit(root, "HEAD");
  const res = runGit(root, ["merge-base", baseCommit, headCommit]);
  if (!res.ok || res.stdout.trim().length === 0) {
    throw new GitTrustError(
      `Unable to compute git merge-base between ${baseRef} (${baseCommit.slice(0, 8)}) and HEAD. Fetch full history (fetch-depth: 0).`,
    );
  }
  return res.stdout.trim();
}

export function readBlobBatch(root: string, ids: readonly string[]): Buffer {
  try {
    return execFileSync("git", [...HARDENED_GIT_FLAGS, "cat-file", "--batch"], {
      cwd: root,
      input: ids.join("\n") + "\n",
      maxBuffer: 65 * 1024 * 1024,
      env: {
        ...process.env,
        GIT_CONFIG_NOSYSTEM: "1",
        GIT_CONFIG_GLOBAL: devNull,
        GIT_OPTIONAL_LOCKS: "0",
      },
      stdio: ["pipe", "pipe", "pipe"],
    });
  } catch {
    throw new GitTrustError("Failed to read Git blob batch.");
  }
}

function resolveGitPrefix(root: string): string {
  const res = runGit(root, ["rev-parse", "--show-prefix"]);
  if (!res.ok) {
    return "";
  }
  const raw = res.stdout.trim();
  return raw.length > 0 ? (raw.endsWith("/") ? raw : `${raw}/`) : "";
}

/**
 * Return the repo-relative directory prefix of `root` without trailing slash ("" at repo root).
 */
export function getGitPrefix(root: string): string {
  return resolveGitPrefix(root).replace(/\/$/, "");
}

function stripGitPrefix(gitPath: string, prefix: string): string | null {
  if (prefix.length === 0) {
    return gitPath;
  }
  return gitPath.startsWith(prefix) ? gitPath.slice(prefix.length) : null;
}

/**
 * Read a file at the git repository root from a verified commit SHA, returning null if absent.
 */
export function gitShowOptionalAtRepoRoot(
  root: string,
  commitSha: string,
  repoRelPath: string,
): string | null {
  const fullSpec = `${commitSha}:${repoRelPath}`;
  const check = runGit(root, ["cat-file", "-e", fullSpec]);
  if (!check.ok) {
    return null;
  }
  const res = runGit(root, ["show", fullSpec]);
  if (!res.ok) {
    throw new GitTrustError(`Failed to read ${repoRelPath} at ${commitSha}: ${res.stderr}`);
  }
  return res.stdout;
}

/**
 * Read a file from a verified commit SHA, returning null only when absent in that tree.
 */
export function gitShowOptionalAtCommit(
  root: string,
  commitSha: string,
  relPath: string,
): string | null {
  const prefix = resolveGitPrefix(root);
  const fullSpec = `${commitSha}:${prefix}${relPath}`;
  const check = runGit(root, ["cat-file", "-e", fullSpec]);
  if (!check.ok) {
    return null;
  }
  const res = runGit(root, ["show", fullSpec]);
  if (!res.ok) {
    throw new GitTrustError(`Failed to read ${relPath} at ${commitSha}: ${res.stderr}`);
  }
  return res.stdout;
}

/**
 * List all tracked files in a verified commit tree relative to `root` using NUL delimiters.
 */
export function listGitTreeFiles(root: string, commitSha: string): readonly string[] {
  const res = runGit(root, ["ls-tree", "-r", "--name-only", "-z", commitSha, "--", "."]);
  if (!res.ok) {
    throw new GitTrustError(`Failed to list tree files at ${commitSha}: ${res.stderr}`);
  }
  return res.stdout.split("\0").filter((item) => item.length > 0);
}

/**
 * List tracked files under `root` that are simultaneously matched by .gitignore.
 */
export function listTrackedGitignoredFiles(root: string): readonly string[] {
  if (!isGitRepo(root)) {
    return [];
  }
  const res = runGit(root, ["ls-files", "-c", "-i", "--exclude-per-directory=.gitignore", "-z"]);
  if (!res.ok) throw new GitTrustError(`Failed to list tracked ignored files: ${res.stderr}`);
  return res.stdout.split("\0").filter((item) => item.length > 0);
}

export const DIFF_PATH_FLAGS = ["--no-relative", "--ignore-submodules=none"] as const;
const DIFF_PATHS = ["diff", ...DIFF_PATH_FLAGS, "-O" + devNull, "-z"];

export function gitDiffNames(root: string, baseSha: string) {
  const res = runGit(root, [...DIFF_PATHS, "--no-renames", "--name-only", baseSha]);
  if (!res.ok) {
    throw new GitTrustError(`Failed to list changed paths from ${baseSha}: ${res.stderr}`);
  }
  return res.stdout.split("\0").slice(0, -1);
}

function recordRenameEntry(
  oldRaw: string,
  newRaw: string,
  prefix: string,
  renameMap: Map<string, string>,
): void {
  const oldPath = stripGitPrefix(oldRaw, prefix);
  const newPath = stripGitPrefix(newRaw, prefix);
  if (oldPath !== null && newPath !== null && oldPath.length > 0 && newPath.length > 0) {
    renameMap.set(newPath, oldPath);
  }
}

/**
 * Map renamed head paths back to their base paths relative to `root` using NUL-delimited `git diff -M -z`.
 */
export function gitDiffRenames(root: string, baseSha: string): ReadonlyMap<string, string> {
  const prefix = resolveGitPrefix(root);
  const res = runGit(root, [...DIFF_PATHS, "--name-status", "-M", "-l1000", baseSha]);
  if (!res.ok) {
    throw new GitTrustError(`Failed to compute git rename map from ${baseSha}: ${res.stderr}`);
  }
  const tokens = res.stdout.split("\0");
  const renameMap = new Map<string, string>();
  let idx = 0;
  while (idx < tokens.length) {
    const status = tokens[idx] ?? "";
    idx += 1;
    if (status.length === 0) {
      continue;
    }
    if (status.startsWith("R") || status.startsWith("C")) {
      if (status.startsWith("R")) {
        recordRenameEntry(tokens[idx] ?? "", tokens[idx + 1] ?? "", prefix, renameMap);
      }
      idx += 2;
      continue;
    }
    idx += 1;
  }
  return renameMap;
}

/**
 * Return both `root`-scoped and repo-wide changed paths using `--no-renames` so renamed configs are caught.
 */
export function gitDiffChangedPaths(
  root: string,
  baseSha: string,
): { readonly scoped: readonly string[]; readonly repoWide: readonly string[] } {
  const prefix = resolveGitPrefix(root);
  const changed = gitDiffNames(root, baseSha);
  const untracked = runGit(root, [
    "ls-files",
    "--full-name",
    "--others",
    "--exclude-per-directory=.gitignore",
    "-z",
    "--",
    ":/",
  ]);
  if (!untracked.ok) throw new GitTrustError("Failed to list untracked files: " + untracked.stderr);
  const scoped = new Set<string>();
  const repoWide = new Set<string>();

  for (const item of [...changed, ...untracked.stdout.split("\0")]) {
    if (item.length === 0) {
      continue;
    }
    repoWide.add(item);
    const stripped = stripGitPrefix(item, prefix);
    if (stripped !== null && stripped.length > 0) {
      scoped.add(stripped);
    }
  }
  return { scoped: [...scoped].toSorted(), repoWide: [...repoWide].toSorted() };
}

/**
 * Independent member scans also protect ignored inputs at the repository root.
 */
export function ignoredRootConfigs(root: string, paths: readonly string[]) {
  if (!getGitPrefix(root) || paths.length === 0) return [];
  const result = runGit(root, [
    "ls-files",
    "--others",
    "--ignored",
    "--exclude-per-directory=.gitignore",
    "--full-name",
    "-z",
    "--",
    ...paths.map((p) => ":(top,literal)" + p),
  ]);
  if (!result.ok) throw new GitTrustError("Could not enumerate ignored configs: " + result.stderr);
  return result.stdout.split("\0").filter(Boolean);
}
