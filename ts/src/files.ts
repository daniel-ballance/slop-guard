/**
 * Safe repository file discovery with root-anchored excludes, symlink blocking, and uncovered-extension tracking.
 */

import fs from "node:fs";
import path from "node:path";
import { GLOBAL_EXCLUDED_SEGMENTS } from "./config-defaults.ts";
import { isUnderAny, normalizeRelPath, type SlopGuardConfig } from "./config.ts";
import { createFinding, type Finding } from "./findings.ts";
import { isSvelteTypeScriptFile } from "./svelte.ts";

const TS_EXTENSIONS: ReadonlySet<string> = new Set([".ts", ".tsx", ".mts", ".cts"]);
const JS_EXTENSIONS: ReadonlySet<string> = new Set([".js", ".jsx", ".mjs", ".cjs"]);
const UNSUPPORTED_EXTENSIONS: ReadonlySet<string> = new Set([".svelte", ".vue", ".astro", ".mdx"]);

export interface DiscoveredFiles {
  readonly sourceTsFiles: readonly string[];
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

function checkConfiguredRolePaths(
  config: SlopGuardConfig,
  sourceTsFiles: readonly string[],
): readonly Finding[] {
  const roleChecks: readonly [string, readonly string[]][] = [
    ["domain_paths", config.domainPaths],
    ["bootstrap_paths", config.bootstrapPaths],
    ["ui_paths", config.uiPaths],
    ["hooks_paths", config.hooksPaths],
    ["sanitizer_paths", config.sanitizerPaths],
  ];
  const findings: Finding[] = [];
  for (const [roleName, prefixes] of roleChecks) {
    for (const prefix of prefixes) {
      if (!sourceTsFiles.some((file) => isUnderAny(file, [prefix]))) {
        findings.push(
          createFinding({
            rule: "empty-role-path",
            path: prefix,
            line: 1,
            blocking: true,
            message: `Configured ${roleName} entry '${prefix}' matched zero TypeScript files.`,
          }),
        );
      }
    }
  }
  return findings;
}

interface ClassifyInput {
  readonly rawSourceFiles: readonly string[];
  readonly testSet: ReadonlySet<string>;
  readonly config: SlopGuardConfig;
  readonly findings: Finding[];
  readonly readText: (relPath: string) => string | null;
}

function classifySourceFiles(input: ClassifyInput): {
  readonly sourceTsFiles: readonly string[];
  readonly sourceJsFiles: readonly string[];
  readonly unsupportedFiles: readonly string[];
} {
  const sourceTsFiles: string[] = [];
  const sourceJsFiles: string[] = [];
  const unsupportedFiles: string[] = [];
  for (const relPath of [...new Set(input.rawSourceFiles)].toSorted()) {
    if (input.testSet.has(relPath)) {
      continue;
    }
    const ext = path.extname(relPath).toLowerCase();
    if (TS_EXTENSIONS.has(ext) || isSvelteTypeScriptFile(relPath, input.readText)) {
      sourceTsFiles.push(relPath);
    } else if (JS_EXTENSIONS.has(ext)) {
      sourceJsFiles.push(relPath);
    } else if (UNSUPPORTED_EXTENSIONS.has(ext)) {
      unsupportedFiles.push(relPath);
      if (input.config.failOnUnsupportedExtensions) {
        input.findings.push(
          createFinding({
            rule: "unsupported-source-extension",
            path: relPath,
            line: 1,
            blocking: true,
            message: `Unsupported source file '${relPath}' is not analyzed by TypeScript AST rules.`,
          }),
        );
      }
    }
  }
  return { sourceTsFiles, sourceJsFiles, unsupportedFiles };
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
    findings.push(
      createFinding({
        rule: "missing-src-tree",
        path: ".",
        line: 1,
        blocking: true,
        message: "No source roots configured or detected (expected `src/` or workspace members).",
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
    const absSrc = path.join(root, srcRoot);
    if (!fs.existsSync(absSrc)) {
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
 * Discover all source, untyped JS, test, and unsupported files under configured roots on disk.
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
  const { sourceTsFiles, sourceJsFiles, unsupportedFiles } = classifySourceFiles({
    rawSourceFiles,
    testSet,
    config,
    findings,
    readText: readDisk,
  });
  const testFiles = [...testSet]
    .filter((relPath) => {
      const ext = path.extname(relPath).toLowerCase();
      return TS_EXTENSIONS.has(ext) || JS_EXTENSIONS.has(ext);
    })
    .toSorted();

  if (config.sourceRoots.length > 0 && sourceTsFiles.length === 0 && findings.length === 0) {
    findings.push(
      createFinding({
        rule: "empty-src-tree",
        path: config.sourceRoots[0] ?? ".",
        line: 1,
        blocking: true,
        message: "No TypeScript files found under configured source roots.",
      }),
    );
  }
  if (sourceTsFiles.length > 0) {
    findings.push(...checkConfiguredRolePaths(config, sourceTsFiles));
  }
  return { sourceTsFiles, sourceJsFiles, testFiles, unsupportedFiles, findings };
}

/**
 * Partition a pre-listed git tree into source, untyped JS, test, and unsupported files.
 */
export function partitionTreeFiles(
  treePaths: readonly string[],
  config: SlopGuardConfig,
  readText?: (relPath: string) => string | null,
): DiscoveredFiles {
  const sourceTsFiles: string[] = [];
  const sourceJsFiles: string[] = [];
  const testFiles: string[] = [];
  const unsupportedFiles: string[] = [];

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
    if (!isUnderAny(relPath, config.sourceRoots)) {
      continue;
    }
    if (TS_EXTENSIONS.has(ext) || isSvelteTypeScriptFile(relPath, readText)) {
      sourceTsFiles.push(relPath);
    } else if (JS_EXTENSIONS.has(ext)) {
      sourceJsFiles.push(relPath);
    } else if (UNSUPPORTED_EXTENSIONS.has(ext)) {
      unsupportedFiles.push(relPath);
    }
  }

  return { sourceTsFiles, sourceJsFiles, testFiles, unsupportedFiles, findings: [] };
}
