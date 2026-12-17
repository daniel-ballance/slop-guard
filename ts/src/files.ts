/**
 * Safe repository file discovery with root-anchored excludes, symlink blocking, and uncovered-extension tracking.
 */

import fs from "node:fs";
import path from "node:path";
import { GLOBAL_EXCLUDED_SEGMENTS } from "./config-defaults.ts";
import {
  findAncestorPolicyRoot,
  isUnderAny,
  normalizeRelPath,
  type SlopGuardConfig,
} from "./config.ts";
import {
  checkConfiguredRolePaths,
  classifySingleSource,
  createClassifyBuckets,
  JS_EXTENSIONS,
  TS_EXTENSIONS,
} from "./file-classify.ts";
import { createFinding, type Finding } from "./findings.ts";

export interface DiscoveredFiles {
  readonly sourceTsFiles: readonly string[];
  readonly allowedJsFiles: readonly string[];
  readonly sourceJsFiles: readonly string[];
  readonly testFiles: readonly string[];
  readonly unsupportedFiles: readonly string[];
  readonly findings: readonly Finding[];
}

interface WalkContext {
  readonly realRoot: string;
  readonly root: string;
  readonly excludePaths: readonly string[];
  readonly collected: string[];
  readonly symlinkFindings: Finding[];
}

function isExcludedPath(relPath: string, excludePaths: readonly string[]): boolean {
  const norm = normalizeRelPath(relPath);
  if (norm.length === 0) {
    return false;
  }
  if (isUnderAny(norm, excludePaths)) {
    return true;
  }
  return norm.split("/").some((segment) => GLOBAL_EXCLUDED_SEGMENTS.has(segment));
}

function hasSymlinkComponent(root: string, relPath: string): boolean {
  let current = root;
  for (const segment of normalizeRelPath(relPath).split("/")) {
    if (segment.length === 0) {
      continue;
    }
    current = path.join(current, segment);
    if (fs.existsSync(current) && fs.lstatSync(current).isSymbolicLink()) {
      return true;
    }
  }
  return false;
}

function isPathWithinRoot(realRoot: string, targetPath: string): boolean {
  try {
    const resolved = fs.realpathSync(targetPath);
    return resolved === realRoot || resolved.startsWith(`${realRoot}${path.sep}`);
  } catch {
    return false;
  }
}

function processWalkEntry(
  ctx: WalkContext,
  currentRel: string,
  entry: fs.Dirent,
  queue: string[],
): void {
  const childRel = normalizeRelPath(`${currentRel}/${entry.name}`);
  if (isExcludedPath(childRel, ctx.excludePaths)) {
    return;
  }
  if (entry.isSymbolicLink()) {
    const outside = !isPathWithinRoot(ctx.realRoot, path.join(ctx.root, childRel));
    ctx.symlinkFindings.push(
      createFinding({
        rule: "escaping-symlink",
        path: childRel,
        line: 1,
        blocking: true,
        message: outside
          ? `Symlink '${childRel}' points outside repository root.`
          : `Symlink '${childRel}' inside source/test root is banned to prevent hidden files.`,
      }),
    );
    return;
  }
  if (entry.isDirectory()) {
    queue.push(childRel);
  } else if (entry.isFile()) {
    ctx.collected.push(childRel);
  }
}

function walkRootDir(ctx: WalkContext, relRoot: string): void {
  const startDir = path.join(ctx.root, relRoot);
  if (hasSymlinkComponent(ctx.root, relRoot) || !isPathWithinRoot(ctx.realRoot, startDir)) {
    ctx.symlinkFindings.push(
      createFinding({
        rule: "escaping-symlink",
        path: relRoot,
        line: 1,
        blocking: true,
        message: `Configured root '${relRoot}' traverses a symlink (symlinks inside roots are banned).`,
      }),
    );
    return;
  }
  if (!fs.existsSync(startDir) || !fs.statSync(startDir).isDirectory()) {
    return;
  }
  const queue: string[] = [relRoot];
  while (queue.length > 0) {
    const currentRel = queue.pop();
    if (currentRel === undefined) {
      continue;
    }
    const entries = fs
      .readdirSync(path.join(ctx.root, currentRel), { withFileTypes: true })
      .toSorted((a, b) => a.name.localeCompare(b.name));
    for (const entry of entries) {
      processWalkEntry(ctx, currentRel, entry, queue);
    }
  }
}

function collectDiskRoots(
  root: string,
  realRoot: string,
  config: SlopGuardConfig,
  findings: Finding[],
): { readonly rawSourceFiles: readonly string[]; readonly rawTestFiles: readonly string[] } {
  const rawSourceFiles: string[] = [];
  const rawTestFiles: string[] = [];
  if (config.sourceRoots.length === 0) {
    const ancestor = findAncestorPolicyRoot(root);
    const hint =
      ancestor !== null
        ? ` Found ancestor policy/workspace root at '${ancestor}'; run from the repository root or configure [ts].source_roots.`
        : "";
    findings.push(
      createFinding({
        rule: "missing-src-tree",
        path: ".",
        line: 1,
        blocking: true,
        message: `No source roots configured or detected (expected \`src/\` or workspace members).${hint}`,
      }),
    );
  }
  const srcCtx: WalkContext = {
    realRoot,
    root,
    excludePaths: config.excludePaths,
    collected: rawSourceFiles,
    symlinkFindings: findings,
  };
  for (const srcRoot of config.sourceRoots) {
    if (!fs.existsSync(path.join(root, srcRoot))) {
      findings.push(
        createFinding({
          rule: "missing-src-tree",
          path: srcRoot,
          line: 1,
          blocking: true,
          message: `Configured source root '${srcRoot}' does not exist.`,
        }),
      );
      continue;
    }
    walkRootDir(srcCtx, srcRoot);
  }
  const testCtx: WalkContext = {
    realRoot,
    root,
    excludePaths: config.excludePaths,
    collected: rawTestFiles,
    symlinkFindings: findings,
  };
  for (const testRoot of config.testRoots) {
    if (fs.existsSync(path.join(root, testRoot))) {
      walkRootDir(testCtx, testRoot);
    }
  }
  return { rawSourceFiles, rawTestFiles };
}

/**
 * Discover all source, allowed JS, untyped JS, test, and unsupported files under configured roots on disk.
 */
export function discoverFilesOnDisk(root: string, config: SlopGuardConfig): DiscoveredFiles {
  const realRoot = fs.realpathSync(root);
  const findings: Finding[] = [];
  const { rawSourceFiles, rawTestFiles } = collectDiskRoots(root, realRoot, config, findings);
  const testSet = new Set(rawTestFiles);
  const readDisk = (relPath: string): string | null => {
    const abs = path.join(root, relPath);
    return fs.existsSync(abs) && fs.statSync(abs).isFile() ? fs.readFileSync(abs, "utf8") : null;
  };
  const buckets = createClassifyBuckets();
  const classifyCtx = { config, findings, readText: readDisk };
  for (const relPath of [...new Set(rawSourceFiles)].toSorted()) {
    if (!testSet.has(relPath)) {
      classifySingleSource(relPath, classifyCtx, buckets);
    }
  }
  const testFiles = [...new Set([...testSet, ...buckets.colocatedTests])]
    .filter((relPath) => {
      const ext = path.extname(relPath).toLowerCase();
      return TS_EXTENSIONS.has(ext) || JS_EXTENSIONS.has(ext);
    })
    .toSorted();

  const scannable = [...buckets.sourceTsFiles, ...buckets.allowedJsFiles];
  if (config.sourceRoots.length > 0 && scannable.length === 0 && findings.length === 0) {
    findings.push(
      createFinding({
        rule: "empty-src-tree",
        path: config.sourceRoots[0] ?? ".",
        line: 1,
        blocking: true,
        message: "No scannable source files found under configured source roots.",
      }),
    );
  }
  if (scannable.length > 0) {
    findings.push(...checkConfiguredRolePaths(config, scannable));
  }
  return {
    sourceTsFiles: buckets.sourceTsFiles,
    allowedJsFiles: buckets.allowedJsFiles,
    sourceJsFiles: buckets.sourceJsFiles,
    testFiles,
    unsupportedFiles: buckets.unsupportedFiles,
    findings,
  };
}

/**
 * Partition a pre-listed git tree into source, allowed JS, untyped JS, test, and unsupported files.
 */
export function partitionTreeFiles(
  treePaths: readonly string[],
  config: SlopGuardConfig,
  readText?: (relPath: string) => string | null,
): DiscoveredFiles {
  const buckets = createClassifyBuckets();
  const testFiles: string[] = [];
  const classifyCtx = {
    config: { ...config, failOnUnsupportedExtensions: false },
    findings: [] as Finding[],
    readText: readText ?? (() => null),
  };

  for (const rawPath of [...treePaths].toSorted()) {
    const relPath = normalizeRelPath(rawPath);
    if (isExcludedPath(relPath, config.excludePaths)) {
      continue;
    }
    const ext = path.extname(relPath).toLowerCase();
    if (isUnderAny(relPath, config.testRoots)) {
      if (TS_EXTENSIONS.has(ext) || JS_EXTENSIONS.has(ext)) {
        testFiles.push(relPath);
      }
      continue;
    }
    if (isUnderAny(relPath, config.sourceRoots)) {
      classifySingleSource(relPath, classifyCtx, buckets);
    }
  }
  return {
    sourceTsFiles: buckets.sourceTsFiles,
    allowedJsFiles: buckets.allowedJsFiles,
    sourceJsFiles: buckets.sourceJsFiles,
    testFiles: [...new Set([...testFiles, ...buckets.colocatedTests])].toSorted(),
    unsupportedFiles: buckets.unsupportedFiles,
    findings: [],
  };
}
