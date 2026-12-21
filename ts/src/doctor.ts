/**
 * Repository diagnostic inspector (`slop-guard-ts doctor`) reporting coverage and uncovered files.
 */

import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import {
  detectReactInWorkspace,
  detectWorkspaceMembers,
  findAncestorPolicyRoot,
  loadConfig,
  type SlopGuardConfig,
} from "./config.ts";
import { REMOVED_RULES } from "./config-defaults.ts";
import { diskExclusions } from "./files-visibility.ts";
import { discoverFilesOnDisk } from "./files.ts";
import { isGitRepo } from "./git.ts";
import { loadLockfileFromDisk } from "./scan.ts";
import { findUnscannedCodeFiles } from "./unscanned.ts";

export interface DoctorReport {
  readonly nodeVersion: string;
  readonly repoRoot: string;
  readonly ancestorPolicyRoot: string | null;
  readonly isGitRepo: boolean;
  readonly lockfileKind: string;
  readonly workspaceMembers: readonly string[];
  readonly sourceRoots: readonly string[];
  readonly testRoots: readonly string[];
  readonly reactDetected: boolean;
  readonly reactEnabled: boolean;
  readonly reactCompilerEnabled: boolean;
  readonly optionalRoles: Readonly<Record<string, readonly string[]>>;
  readonly discoveredCounts: {
    readonly tsFiles: number;
    readonly allowedJsFiles: number;
    readonly jsFiles: number;
    readonly testFiles: number;
    readonly unsupportedFiles: number;
    readonly unscannedCodeFiles: number;
  };
  readonly unsupportedFiles: readonly string[];
  readonly uncoveredRoots: readonly string[];
  readonly unscannedCodeFiles: readonly string[];
  readonly warnings: readonly string[];
  readonly waiverCount: number;
  readonly availableTools: Readonly<Record<string, string | null>>;
}

const INSPECTED_TOOLS = [
  "git",
  "node",
  "pnpm",
  "npm",
  "tsc",
  "biome",
  "eslint",
  "prettier",
  "oxlint",
  "oxfmt",
  "knip",
  "vitest",
];

function findExecutable(name: string, root: string): string | null {
  const localBin = path.join(root, "node_modules", ".bin", name);
  if (fs.existsSync(localBin)) {
    return localBin;
  }
  try {
    const out = execFileSync("which", [name], {
      encoding: "utf8",
      stdio: ["ignore", "pipe", "ignore"],
    }).trim();
    return out.length > 0 ? out : null;
  } catch {
    return null;
  }
}

function detectLockfileKind(root: string, config: SlopGuardConfig): string {
  const lock = loadLockfileFromDisk(root, config.authoritativeLockfile);
  const error = lock.parseError ?? lock.secondary?.parseError;
  if (error) return `CONFLICT: ${error}`;
  if (lock.kind === "unsupported") return `${lock.filePath} (semver shim retirement unavailable)`;
  if (lock.secondary)
    return `${lock.filePath} (authoritative, secondary ${lock.secondary.filePath} present)`;
  if (lock.importerPrefix)
    return `${lock.filePath} (parent pnpm workspace, importer ${lock.importerPrefix})`;
  return lock.filePath ?? "none";
}

function readOptional(filePath: string): string | null {
  return fs.existsSync(filePath) && fs.statSync(filePath).isFile()
    ? fs.readFileSync(filePath, "utf8")
    : null;
}

export function uncoveredRoots(config: SlopGuardConfig): string[] {
  const prefixes = config.verification.areas.flatMap((area) => area.paths);
  if (!config.verification.areas.length) return [];
  return config.sourceRoots.filter(
    (root) => !prefixes.some((p) => p === "." || p === root || root.startsWith(p + "/")),
  );
}

function removedRuleWarnings(config: SlopGuardConfig): string[] {
  return [...new Set(config.disabledRules)]
    .filter((rule) => REMOVED_RULES.has(rule))
    .toSorted()
    .map(
      (rule) =>
        `Removed rule '${rule}' in disabled_rules; remove this entry. Shim retirement checks still apply.`,
    );
}

/**
 * Inspect repository layout, workspaces, roles, uncovered extensions, and local toolchain availability.
 */
export function runDoctor(root: string): DoctorReport {
  const config = loadConfig(root);
  const excluded = diskExclusions(root, config);
  const discovered = discoverFilesOnDisk(root, config, excluded);
  const pkgJsonText = readOptional(path.join(root, "package.json"));
  const wsMembers = detectWorkspaceMembers(
    root,
    readOptional(path.join(root, "pnpm-workspace.yaml")),
    pkgJsonText,
  );
  const unscannedCodeFiles = findUnscannedCodeFiles(root, config, excluded);
  const ancestorPolicyRoot = fs.existsSync(path.join(root, "slop-guard.toml"))
    ? null
    : findAncestorPolicyRoot(root);
  const warnings = removedRuleWarnings(config);
  const tools: Record<string, string | null> = {};
  for (const tool of INSPECTED_TOOLS) {
    tools[tool] = findExecutable(tool, root);
  }
  return {
    nodeVersion: process.version,
    repoRoot: root,
    ancestorPolicyRoot,
    isGitRepo: isGitRepo(root),
    lockfileKind: detectLockfileKind(root, config),
    workspaceMembers: wsMembers,
    sourceRoots: config.sourceRoots,
    testRoots: config.testRoots,
    reactDetected: detectReactInWorkspace(root, wsMembers),
    reactEnabled: config.react,
    reactCompilerEnabled: config.reactCompiler,
    optionalRoles: {
      domain_paths: config.domainPaths,
      shim_paths: config.shimPaths,
      bootstrap_paths: config.bootstrapPaths,
      ui_paths: config.uiPaths,
      hooks_paths: config.hooksPaths,
      sanitizer_paths: config.sanitizerPaths,
    },
    discoveredCounts: {
      tsFiles: discovered.sourceTsFiles.length,
      allowedJsFiles: discovered.allowedJsFiles.length,
      jsFiles: discovered.sourceJsFiles.length,
      testFiles: discovered.testFiles.length,
      unsupportedFiles: discovered.unsupportedFiles.length,
      unscannedCodeFiles: unscannedCodeFiles.length,
    },
    unsupportedFiles: discovered.unsupportedFiles,
    uncoveredRoots: uncoveredRoots(config),
    unscannedCodeFiles,
    warnings,
    waiverCount: config.waivers.length,
    availableTools: tools,
  };
}
