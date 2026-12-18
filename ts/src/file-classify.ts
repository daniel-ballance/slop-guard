/**
 * File extension classification and role-path validation for repository file discovery.
 */

import path from "node:path";
import { isUnderAny, type SlopGuardConfig } from "./config.ts";
import { createFinding, type Finding } from "./findings.ts";
import { isSvelteTypeScriptFile } from "./svelte.ts";

export const TS_EXTENSIONS: ReadonlySet<string> = new Set([".ts", ".tsx", ".mts", ".cts"]);
export const JS_EXTENSIONS: ReadonlySet<string> = new Set([".js", ".jsx", ".mjs", ".cjs"]);
const UNSUPPORTED_EXTENSIONS: ReadonlySet<string> = new Set([".svelte", ".vue", ".astro", ".mdx"]);
const COLOCATED_TEST_RE = /(?:\.test|\.spec)\.[cm]?[jt]sx?$/i;

export interface ClassifyBuckets {
  readonly sourceTsFiles: string[];
  readonly allowedJsFiles: string[];
  readonly sourceJsFiles: string[];
  readonly colocatedTests: string[];
  readonly unsupportedFiles: string[];
}

export interface ClassifyContext {
  readonly config: SlopGuardConfig;
  readonly findings: Finding[];
  readonly readText: (relPath: string) => string | null;
}

/**
 * Create empty mutable buckets for classifying discovered source files.
 */
export function createClassifyBuckets(): ClassifyBuckets {
  return {
    sourceTsFiles: [],
    allowedJsFiles: [],
    sourceJsFiles: [],
    colocatedTests: [],
    unsupportedFiles: [],
  };
}

/**
 * Classify a single source-root file into TS, allowed JS, untyped JS, co-located test, or unsupported.
 */
export function classifySingleSource(
  relPath: string,
  ctx: ClassifyContext,
  buckets: ClassifyBuckets,
): void {
  const ext = path.extname(relPath).toLowerCase();
  if ((TS_EXTENSIONS.has(ext) || JS_EXTENSIONS.has(ext)) && COLOCATED_TEST_RE.test(relPath)) {
    buckets.colocatedTests.push(relPath);
    return;
  }
  if (TS_EXTENSIONS.has(ext) || isSvelteTypeScriptFile(relPath, ctx.readText)) {
    buckets.sourceTsFiles.push(relPath);
  } else if (JS_EXTENSIONS.has(ext)) {
    if (
      ctx.config.allowedJsPaths.some((p) =>
        p.endsWith("/") ? relPath.startsWith(p) : p === relPath,
      )
    ) {
      buckets.allowedJsFiles.push(relPath);
    } else {
      buckets.sourceJsFiles.push(relPath);
    }
  } else if (UNSUPPORTED_EXTENSIONS.has(ext)) {
    buckets.unsupportedFiles.push(relPath);
    if (ctx.config.failOnUnsupportedExtensions) {
      ctx.findings.push(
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

/**
 * Verify every configured role path matches at least one scannable source file.
 */
export function checkConfiguredRolePaths(
  config: SlopGuardConfig,
  scannedSources: readonly string[],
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
      if (!scannedSources.some((file) => isUnderAny(file, [prefix]))) {
        findings.push(
          createFinding({
            rule: "empty-role-path",
            path: prefix,
            line: 1,
            blocking: true,
            message: `Configured ${roleName} entry '${prefix}' matched zero source files.`,
          }),
        );
      }
    }
  }
  return findings;
}
