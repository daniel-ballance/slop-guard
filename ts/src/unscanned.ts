/**
 * Unscanned first-party JS/TS file discovery for `slop-guard-ts doctor`.
 */

import fs from "node:fs";
import path from "node:path";
import { diskExclusions } from "./files-visibility.ts";
import { isUnderAny, normalizeRelPath, type SlopGuardConfig } from "./config.ts";

const CODE_EXTENSIONS: ReadonlySet<string> = new Set([
  ".ts",
  ".tsx",
  ".mts",
  ".cts",
  ".js",
  ".jsx",
  ".mjs",
  ".cjs",
  ".svelte",
]);

function isCoveredByRoots(relPath: string, config: SlopGuardConfig): boolean {
  return (
    config.allowedToolConfigs.includes(relPath) ||
    isUnderAny(relPath, config.sourceRoots) ||
    isUnderAny(relPath, config.testRoots)
  );
}

function processUnscannedEntry(
  relDir: string,
  entry: fs.Dirent,
  ctx: { config: SlopGuardConfig; excluded: (file: string) => boolean },
  queue: string[],
  found: string[],
): void {
  if (entry.isSymbolicLink()) {
    return;
  }
  const childRel = relDir.length === 0 ? entry.name : normalizeRelPath(`${relDir}/${entry.name}`);
  if (ctx.excluded(childRel)) {
    return;
  }
  if (entry.isDirectory()) {
    queue.push(childRel);
    return;
  }
  const ext = path.extname(childRel).toLowerCase();
  if (entry.isFile() && CODE_EXTENSIONS.has(ext) && !isCoveredByRoots(childRel, ctx.config)) {
    found.push(childRel);
  }
}

/**
 * Walk `root` and return sorted non-excluded JS/TS files outside `source_roots` and `test_roots`.
 */
export function findUnscannedCodeFiles(
  root: string,
  config: SlopGuardConfig,
  excluded = diskExclusions(root, config),
): readonly string[] {
  if (!fs.existsSync(root) || !fs.lstatSync(root).isDirectory()) {
    return [];
  }
  const found: string[] = [];
  const queue: string[] = [""];
  const ctx = { config, excluded };

  while (queue.length > 0) {
    const relDir = queue.pop();
    if (relDir === undefined) {
      continue;
    }
    const absDir = relDir.length === 0 ? root : path.join(root, relDir);
    const entries = fs
      .readdirSync(absDir, { withFileTypes: true })
      .toSorted((a, b) => a.name.localeCompare(b.name));
    for (const entry of entries) {
      processUnscannedEntry(relDir, entry, ctx, queue, found);
    }
  }
  return found.toSorted();
}
