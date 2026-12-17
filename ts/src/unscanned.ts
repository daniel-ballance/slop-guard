/**
 * Unscanned first-party JS/TS file discovery for `slop-guard-ts doctor`.
 */

import fs from "node:fs";
import path from "node:path";
import { GLOBAL_EXCLUDED_SEGMENTS } from "./config-defaults.ts";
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
]);

function isExcluded(relPath: string, excludePaths: readonly string[]): boolean {
  const norm = normalizeRelPath(relPath);
  if (norm.length === 0) {
    return false;
  }
  if (isUnderAny(norm, excludePaths)) {
    return true;
  }
  return norm.split("/").some((segment) => GLOBAL_EXCLUDED_SEGMENTS.has(segment));
}

function isCoveredByRoots(relPath: string, config: SlopGuardConfig): boolean {
  return isUnderAny(relPath, config.sourceRoots) || isUnderAny(relPath, config.testRoots);
}

function processUnscannedEntry(
  relDir: string,
  entry: fs.Dirent,
  config: SlopGuardConfig,
  queue: string[],
  found: string[],
): void {
  if (entry.isSymbolicLink()) {
    return;
  }
  const childRel = relDir.length === 0 ? entry.name : normalizeRelPath(`${relDir}/${entry.name}`);
  if (isExcluded(childRel, config.excludePaths)) {
    return;
  }
  if (entry.isDirectory()) {
    queue.push(childRel);
    return;
  }
  const ext = path.extname(childRel).toLowerCase();
  if (entry.isFile() && CODE_EXTENSIONS.has(ext) && !isCoveredByRoots(childRel, config)) {
    found.push(childRel);
  }
}

/**
 * Walk `root` and return sorted non-excluded JS/TS files outside `source_roots` and `test_roots`.
 */
export function findUnscannedCodeFiles(root: string, config: SlopGuardConfig): readonly string[] {
  if (!fs.existsSync(root) || !fs.lstatSync(root).isDirectory()) {
    return [];
  }
  const found: string[] = [];
  const queue: string[] = [""];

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
      processUnscannedEntry(relDir, entry, config, queue, found);
    }
  }
  return found.toSorted();
}
