import type { approvalObjects } from "../approval-blobs.ts";
import { APPROVAL_FILE, comparePaths, validateApprovalPath } from "../approval-record.ts";
import fs from "node:fs";
import path from "node:path";
import { isUnderAny, type SlopGuardConfig } from "../config.ts";
import { createFinding } from "../findings.ts";
import { getGitPrefix, ignoredRootConfigs, gitDiffChangedPaths } from "../git.ts";
import { diskReader } from "../config-paths.ts";
import { commitReader } from "../git-snapshot.ts";
import { protectExtends } from "./config-extends.ts";
import type { Visibility } from "../files-visibility.ts";
import { weakenedShimPaths } from "./shim-metadata.ts";

interface ProtectedDisk {
  readonly visibility: Visibility | null;
  readonly objects: ReturnType<typeof approvalObjects>;
}

function protectedDiskFiles(
  root: string,
  paths: readonly string[],
  disk: ProtectedDisk,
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
      if (!stat.isDirectory() || disk.objects.submodules.has(prefix)) {
        files.add(prefix);
        break;
      }
      if (prefix === file && paths.includes(file)) queue.push(prefix);
    }
  }
  return walkProtected(root, queue, files, disk);
}
function walkProtected(
  root: string,
  queue: string[],
  files: Set<string>,
  { visibility, objects }: ProtectedDisk,
) {
  const seen = new Set<string>();
  for (const dir of queue) {
    if (seen.has(dir) || visibility?.scoped(dir)) continue;
    seen.add(dir);
    for (const item of fs.readdirSync(path.join(root, dir), { withFileTypes: true })) {
      const file = dir + "/" + item.name;
      if (item.isDirectory() && !objects.submodules.has(file)) queue.push(file);
      else files.add(file);
    }
  }
  return files;
}

function protectedDiff(
  root: string,
  read: (file: string) => string | null,
  changes: Set<string>,
  options: ProtectedDisk & {
    paths: string[];
    approved: boolean;
  },
) {
  const {
    paths,
    approved,
    objects: { files },
  } = options;
  const disk = diskReader(root, options.objects.submodules);
  const protectedPaths = protectExtends(files, paths, read);
  if (approved) {
    const head = protectedDiskFiles(root, paths, options);
    for (const file of protectExtends([...head], paths, disk)) protectedPaths.add(file);
  }
  const current = protectedDiskFiles(root, paths, options, protectedPaths);
  const allPaths = [...protectedPaths];
  for (const file of files) {
    if ((protectedPaths.has(file) || isUnderAny(file, paths)) && !current.has(file))
      changes.add(file);
  }
  for (const file of current) changes.add(file);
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
  options: ProtectedDisk & { protectConfigs: boolean; head: SlopGuardConfig | null },
) {
  const { protectConfigs, visibility, head, objects } = options;
  const changed = gitDiffChangedPaths(root, baseSha);
  const policies = ["slop-guard.toml", "waivers.toml"];
  const { files } = objects;
  const candidates = new Set(changed.scoped.filter((file) => !visibility?.scoped(file)));
  const paths = protectConfigs ? protectedInputs(config, head, visibility) : policies;
  const { allPaths, protectedPaths } = protectedDiff(
    root,
    commitReader(root, baseSha, config, false),
    candidates,
    { objects, visibility, paths, approved: !!head },
  );
  const tracked = new Set(files);
  const shimChanges = new Set(changed.scoped);
  for (const file of protectedDiskFiles(root, config.shimPaths, options)) {
    if (!tracked.has(file)) shimChanges.add(file);
  }
  const weakened = weakenedShimPaths(root, baseSha, config, [...shimChanges], {
    files: tracked,
    read: diskReader(root, objects.submodules),
  });
  for (const file of weakened) candidates.add(file);
  const protectedPath = (file: string) =>
    protectedPaths.has(file) ||
    isUnderAny(file, paths) ||
    allPaths.some((candidate) => candidate.startsWith(file + "/"));
  const selected = new Set(
    [...candidates].filter((file) => weakened.has(file) || protectedPath(file)),
  );
  function addRepositoryPaths() {
    for (const file of objects.submodules) if (protectedPath(file)) selected.add(file);
    const prefix = getGitPrefix(root);
    if (prefix && (config.protectRepoApproval || head?.protectRepoApproval))
      selected.add(path.posix.relative("/" + prefix, "/" + APPROVAL_FILE));
    for (const file of [
      ...changed.repoWide,
      ...objects.repoModules,
      ...ignoredRootConfigs(root, allPaths),
    ]) {
      if (!visibility?.skipped(file) && protectedPath(file))
        selected.add(path.posix.relative("/" + prefix, "/" + file));
    }
  }
  if (protectConfigs) addRepositoryPaths();
  selected.delete(APPROVAL_FILE);
  const rows = objects
    .rows([...selected].toSorted(comparePaths))
    .filter((row) => row.base !== row.head);
  const findings = rows.map(({ path: file }) =>
    protectedFinding(root, file, config, weakened.has(file)),
  );
  return { rows, findings };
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
