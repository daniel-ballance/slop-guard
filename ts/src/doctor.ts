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
import { discoverFilesOnDisk } from "./files.ts";
import { isGitRepo } from "./git.ts";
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
  readonly unscannedCodeFiles: readonly string[];
  readonly waiverCount: number;
  readonly availableTools: Readonly<Record<string, string | null>>;
}

const INSPECTED_TOOLS = ["git", "node", "pnpm", "npm", "tsc", "oxlint", "oxfmt", "knip", "vitest"];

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

function detectAncestorWorkspaceLockfile(root: string): string | null {
  let current = path.dirname(root);
  for (let depth = 0; depth < 5; depth += 1) {
    if (
      fs.existsSync(path.join(current, "pnpm-workspace.yaml")) &&
      fs.existsSync(path.join(current, "pnpm-lock.yaml"))
    ) {
      const rel = path.relative(root, path.join(current, "pnpm-lock.yaml"));
      return `${rel} (parent pnpm workspace)`;
    }
    const parent = path.dirname(current);
    if (parent === current) {
      break;
    }
    current = parent;
  }
  return null;
}

function detectLockfileKind(root: string, config: SlopGuardConfig): string {
  const hasPnpm = fs.existsSync(path.join(root, "pnpm-lock.yaml"));
  const hasNpm = fs.existsSync(path.join(root, "package-lock.json"));
  if (hasPnpm && hasNpm) {
    if (config.authoritativeLockfile !== null) {
      const secondary =
        config.authoritativeLockfile === "pnpm-lock.yaml" ? "package-lock.json" : "pnpm-lock.yaml";
      return `${config.authoritativeLockfile} (authoritative; secondary ${secondary} present)`;
    }
    return "CONFLICT: both pnpm-lock.yaml and package-lock.json (set [ts].authoritative_lockfile if intentional)";
  }
  if (hasPnpm) {
    return "pnpm-lock.yaml";
  }
  if (hasNpm) {
    return "package-lock.json";
  }
  if (fs.existsSync(path.join(root, "yarn.lock"))) {
    return "yarn.lock (unsupported)";
  }
  if (fs.existsSync(path.join(root, "bun.lock")) || fs.existsSync(path.join(root, "bun.lockb"))) {
    return "bun.lock (unsupported)";
  }
  return detectAncestorWorkspaceLockfile(root) ?? "none";
}

function readOptional(filePath: string): string | null {
  return fs.existsSync(filePath) && fs.statSync(filePath).isFile()
    ? fs.readFileSync(filePath, "utf8")
    : null;
}

/**
 * Inspect repository layout, workspaces, roles, uncovered extensions, and local toolchain availability.
 */
export function runDoctor(root: string): DoctorReport {
  const config = loadConfig(root);
  const discovered = discoverFilesOnDisk(root, config);
  const pkgJsonText = readOptional(path.join(root, "package.json"));
  const wsMembers = detectWorkspaceMembers(
    root,
    readOptional(path.join(root, "pnpm-workspace.yaml")),
    pkgJsonText,
  );
  const unscannedCodeFiles = findUnscannedCodeFiles(root, config);
  const ancestorPolicyRoot = fs.existsSync(path.join(root, "slop-guard.toml"))
    ? null
    : findAncestorPolicyRoot(root);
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
    unscannedCodeFiles,
    waiverCount: config.waivers.length,
    availableTools: tools,
  };
}
