import { APPROVAL_FILE, validateApprovalPath } from "../approval-record.ts";
import fs from "node:fs";
import path from "node:path";
import { isUnderAny, type SlopGuardConfig } from "../config.ts";
import { createFinding, type Finding } from "../findings.ts";
import { getGitPrefix, ignoredRootConfigs, gitDiffChangedPaths, listGitTreeFiles } from "../git.ts";
import { diskReader } from "../config-paths.ts";
import { commitReader } from "../git-snapshot.ts";
import { protectExtends } from "./config-extends.ts";
import type { Visibility } from "../files-visibility.ts";
import { weakenedShimPaths } from "./shim-metadata.ts";

function protectedDiskFiles(
  root: string,
  paths: readonly string[],
  visibility: Visibility | null,
  exact: Iterable<string> = [],
) {
  const files = new Set<string>();
  const queue: string[] = [];
  for (const file of [...paths, ...exact]) {
    let prefix = "";
    for (const part of file.split("/")) {
      prefix = path.posix.join(prefix, part);
      const stat = fs.lstatSync(path.join(root, prefix), { throwIfNoEntry: false });
      if (!stat) break;
      if (!stat.isDirectory()) {
        files.add(prefix);
        break;
      }
      if (prefix === file && paths.includes(file)) queue.push(prefix);
    }
  }
  return walkProtected(root, queue, files, visibility);
}
function walkProtected(
  root: string,
  queue: string[],
  files: Set<string>,
  visibility: Visibility | null,
) {
  const seen = new Set<string>();
  for (const dir of queue) {
    if (seen.has(dir) || visibility?.scoped(dir)) continue;
    seen.add(dir);
    for (const item of fs.readdirSync(path.join(root, dir), { withFileTypes: true })) {
      const file = dir + "/" + item.name;
      if (item.isDirectory()) queue.push(file);
      else files.add(file);
    }
  }
  return files;
}

function protectedDiff(
  root: string,
  read: (file: string) => string | null,
  changes: Set<string>,
  options: {
    visibility: Visibility | null;
    files: readonly string[];
    paths: string[];
    approved: boolean;
  },
) {
  const { files, paths, approved } = options;
  const disk = diskReader(root);
  const protectedPaths = protectExtends(files, paths, read);
  if (approved) {
    const head = protectedDiskFiles(root, paths, options.visibility);
    for (const file of protectExtends([...head], paths, disk)) protectedPaths.add(file);
  }
  const current = protectedDiskFiles(root, paths, options.visibility, protectedPaths);
  const allPaths = [...protectedPaths];
  for (const file of files) {
    if ((protectedPaths.has(file) || isUnderAny(file, paths)) && !current.has(file))
      changes.add(file);
  }
  for (const file of current) {
    if (changes.has(file)) continue;
    const text = disk(file);
    if (text === null || text !== read(file)) changes.add(file);
  }
  return { allPaths, protectedPaths };
}
function protectedInputs(
  config: SlopGuardConfig,
  head: SlopGuardConfig | null,
  visibility: Visibility | null,
) {
  return [
    ...new Set([
      ...config.protectedPaths,
      ...(head?.protectedPaths ?? []),
      ...(visibility?.ignoreFiles ?? []),
    ]),
  ];
}

/**
 * Flag modifications to protected rubric/config/workflow paths relative to `baseSha` (scoped + repo-wide).
 */
export function checkProtectedConfigChanges(
  root: string,
  baseSha: string,
  config: SlopGuardConfig,
  options: { protectConfigs: boolean; visibility: Visibility | null; head: SlopGuardConfig | null },
): readonly Finding[] {
  const { protectConfigs, visibility, head } = options;
  const changed = gitDiffChangedPaths(root, baseSha);
  const policies = ["slop-guard.toml", "waivers.toml"];
  const files = listGitTreeFiles(root, baseSha);
  const candidates = new Set(changed.scoped.filter((file) => !visibility?.scoped(file)));
  const paths = protectConfigs ? protectedInputs(config, head, visibility) : policies;
  const { allPaths, protectedPaths } = protectedDiff(
    root,
    commitReader(root, baseSha, config, false),
    candidates,
    {
      files,
      visibility,
      paths,
      approved: !!head,
    },
  );
  const tracked = new Set(files);
  const shimChanges = new Set(changed.scoped);
  for (const file of protectedDiskFiles(root, config.shimPaths, visibility)) {
    if (!tracked.has(file)) shimChanges.add(file);
  }
  const weakened = weakenedShimPaths(root, baseSha, config, [...shimChanges], tracked);
  for (const file of weakened) candidates.add(file);
  const protectedPath = (file: string) =>
    protectedPaths.has(file) ||
    isUnderAny(file, paths) ||
    allPaths.some((candidate) => candidate.startsWith(file + "/"));
  const selected = new Set(
    [...candidates].filter((file) => weakened.has(file) || protectedPath(file)),
  );
  if (protectConfigs) {
    const prefix = getGitPrefix(root);
    for (const file of [...changed.repoWide, ...ignoredRootConfigs(root, allPaths)]) {
      if (!visibility?.skipped(file) && protectedPath(file))
        selected.add(path.posix.relative("/" + prefix, "/" + file));
    }
  }
  selected.delete(APPROVAL_FILE);
  return [...selected]
    .toSorted()
    .map((file) => protectedFinding(root, file, config, weakened.has(file)));
}

function protectedFinding(root: string, file: string, config: SlopGuardConfig, weakened: boolean) {
  validateApprovalPath(file);
  const first =
    file === "slop-guard.toml" && !config.hasTsPolicy && fs.existsSync(path.join(root, file));
  const reason = weakened
    ? "A surviving shim weakened or removed its retirement trigger."
    : first
      ? "The base has no slop-guard policy for TypeScript. This looks like first adoption."
      : `Protected rubric/config path '${file}' changed without approval.`;
  return createFinding({
    rule: "protected-config-modified",
    path: file,
    line: 1,
    blocking: true,
    message:
      reason +
      " An owner must review the listed paths, run slop-guard-ts approve --base <ref> at a terminal and commit slop-guard.approval.",
  });
}
