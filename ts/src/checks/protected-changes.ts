import fs from "node:fs";
import path from "node:path";
import { isUnderAny, type SlopGuardConfig } from "../config.ts";
import { createFinding, type Finding } from "../findings.ts";
import { ignoredRootConfigs, gitDiffChangedPaths, listGitTreeFiles } from "../git.ts";
import { diskReader } from "../config-paths.ts";
import { commitReader } from "../git-snapshot.ts";
import { protectExtends } from "./config-extends.ts";
import { weakenedShimPaths } from "./shim-metadata.ts";

function protectedDiskFiles(root: string, paths: readonly string[], exact: Iterable<string> = []) {
  const files = new Set<string>();
  const seen = new Set<string>();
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
  for (const dir of queue) {
    if (seen.has(dir)) continue;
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
  options: { files: readonly string[]; paths: string[]; approved: boolean },
) {
  const { files, paths, approved } = options;
  const disk = diskReader(root);
  const protectedPaths = protectExtends(files, paths, read);
  if (approved) {
    const head = protectedDiskFiles(root, paths);
    for (const file of protectExtends([...head], paths, disk)) protectedPaths.add(file);
  }
  const current = protectedDiskFiles(root, paths, protectedPaths);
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
  return { allPaths, paths, protectedPaths };
}

/**
 * Flag modifications to protected rubric/config/workflow paths relative to `baseSha` (scoped + repo-wide).
 */
export function checkProtectedConfigChanges(
  root: string,
  baseSha: string,
  config: SlopGuardConfig,
  protectConfigs: boolean,
  head?: SlopGuardConfig | null,
): readonly Finding[] {
  const changed = gitDiffChangedPaths(root, baseSha);
  const policies = ["slop-guard.toml", "waivers.toml"];
  const files = listGitTreeFiles(root, baseSha);
  const candidates = new Set(changed.scoped);
  const { allPaths, paths, protectedPaths } = protectedDiff(
    root,
    commitReader(root, baseSha, config, false),
    candidates,
    {
      files,
      paths: protectConfigs
        ? [...new Set([...config.protectedPaths, ...(head?.protectedPaths ?? [])])]
        : policies,
      approved: !!head,
    },
  );
  const tracked = new Set(files);
  const shimChanges = new Set(changed.scoped);
  for (const file of protectedDiskFiles(root, config.shimPaths)) {
    if (!tracked.has(file)) shimChanges.add(file);
  }
  const weakened = weakenedShimPaths(root, baseSha, config, [...shimChanges], tracked);
  for (const file of weakened) candidates.add(file);
  if (protectConfigs) {
    for (const file of changed.repoWide) candidates.add(file);
    for (const file of ignoredRootConfigs(root, allPaths)) candidates.add(file);
  }
  return [...candidates]
    .filter(
      (file) =>
        weakened.has(file) ||
        policies.includes(file) ||
        protectedPaths.has(file) ||
        isUnderAny(file, paths) ||
        allPaths.some((protectedPath) => protectedPath.startsWith(file + "/")),
    )
    .toSorted()
    .map((file) =>
      createFinding({
        rule: "protected-config-modified",
        path: file,
        line: 1,
        blocking: true,
        message: weakened.has(file)
          ? "A surviving shim weakened or removed its retirement trigger. Restore it or obtain owner review and re-run with --allow-config-changes."
          : file === "slop-guard.toml" &&
              !config.hasTsPolicy &&
              fs.existsSync(path.join(root, file))
            ? "The base has no slop-guard policy for TypeScript. This looks like first adoption. An owner should review slop-guard.toml and re-run with --allow-config-changes."
            : `Protected rubric/config path '${file}' modified without --allow-config-changes.`,
      }),
    );
}
