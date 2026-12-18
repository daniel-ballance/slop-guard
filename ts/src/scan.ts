/**
 * Repository scanner orchestrating all static checks on working trees or git commit snapshots.
 */

import fs from "node:fs";
import path from "node:path";
import {
  checkComments,
  checkDuplicateBlocks,
  checkEscapes,
  checkFileStructure,
  checkImportsAndLayers,
  checkProdTestDetection,
  checkReactGuardrails,
  checkShadowToolConfigsInTree,
  checkShadowToolConfigsOnDisk,
  checkShims,
  checkTestIntegrity,
  checkTrackedGitignoredFiles,
  checkUntypedJsInSrc,
  parseLockfileSnapshot,
  type LockfileSnapshot,
} from "./checks/index.ts";
import { normalizeRelPath, type AuthoritativeLockfile, type SlopGuardConfig } from "./config.ts";
import { discoverFilesOnDisk, partitionTreeFiles, type DiscoveredFiles } from "./files.ts";
import { createFinding, type Finding } from "./findings.ts";
import {
  getGitPrefix,
  gitShowOptionalAtCommit,
  gitShowOptionalAtRepoRoot,
  listGitTreeFiles,
} from "./git.ts";
import { sourceScriptFilters } from "./checks/test-integrity-callbacks.ts";
import { compilerChecked } from "./checks/checked-js.ts";
import { manifests, scriptFilters } from "./checks/manifests.ts";
import type { ParsedSource } from "./syntax.ts";
import { JS_EXTENSIONS } from "./file-classify.ts";
import { findUnscannedCodeFiles } from "./unscanned.ts";
import { productionGraph } from "./checks/production-graph.ts";

export interface ScanReport {
  readonly findings: readonly Finding[];
  readonly sourceFileCount: number;
  readonly testFileCount: number;
  readonly unsupportedFiles: readonly string[];
}

interface ScanExecutionInput {
  readonly root?: string;
  readonly inventory: readonly string[];
  readonly policyRead: (file: string) => string | null;
  readonly baseFiles?: ReadonlySet<string> | undefined;
  readonly discovered: DiscoveredFiles;
  readonly readText: (relPath: string) => string | null;
  readonly config: SlopGuardConfig;
  readonly lockfile: LockfileSnapshot;
  readonly initialFindings: readonly Finding[];
  readonly todayIso: string;
}

function readOptionalDisk(filePath: string): string | null {
  return fs.existsSync(filePath) && fs.statSync(filePath).isFile()
    ? fs.readFileSync(filePath, "utf8")
    : null;
}

function loadAncestorPnpmLockFromDisk(root: string): LockfileSnapshot | null {
  let current = path.dirname(root);
  for (let depth = 0; depth < 5; depth += 1) {
    const wsYaml = path.join(current, "pnpm-workspace.yaml");
    const pnpmLock = readOptionalDisk(path.join(current, "pnpm-lock.yaml"));
    if (fs.existsSync(wsYaml) && pnpmLock !== null) {
      const memberPrefix = normalizeRelPath(path.relative(current, root));
      return parseLockfileSnapshot({
        pnpmLockText: pnpmLock,
        packageLockText: null,
        unsupportedLockName: null,
        importerPrefix: memberPrefix,
      });
    }
    const parent = path.dirname(current);
    if (parent === current) {
      break;
    }
    current = parent;
  }
  return null;
}

export function loadLockfileFromDisk(
  root: string,
  authoritativeLockfile: AuthoritativeLockfile | null,
): LockfileSnapshot {
  const pnpmLockText = readOptionalDisk(path.join(root, "pnpm-lock.yaml"));
  const packageLockText = readOptionalDisk(path.join(root, "package-lock.json"));
  const unsupported =
    UNSUPPORTED_LOCKS.find((name) => fs.existsSync(path.join(root, name))) ?? null;
  if (
    authoritativeLockfile === null &&
    pnpmLockText === null &&
    packageLockText === null &&
    unsupported === null
  ) {
    const ancestor = loadAncestorPnpmLockFromDisk(root);
    if (ancestor !== null) {
      return ancestor;
    }
  }
  return parseLockfileSnapshot({
    pnpmLockText,
    packageLockText,
    unsupportedLockName: unsupported,
    authoritativeLockfile,
  });
}

const UNSUPPORTED_LOCKS = ["npm-shrinkwrap.json", "yarn.lock", "bun.lock", "bun.lockb"];

function detectUnsupportedLockInSet(pathSet: ReadonlySet<string>): string | null {
  for (const name of UNSUPPORTED_LOCKS) {
    if (pathSet.has(name)) {
      return name;
    }
  }
  return null;
}

function loadAncestorPnpmLockFromCommit(root: string, commitSha: string): LockfileSnapshot | null {
  const prefix = getGitPrefix(root);
  if (prefix.length === 0) {
    return null;
  }
  const wsYaml = gitShowOptionalAtRepoRoot(root, commitSha, "pnpm-workspace.yaml");
  const rootLock = gitShowOptionalAtRepoRoot(root, commitSha, "pnpm-lock.yaml");
  if (wsYaml === null || rootLock === null) {
    return null;
  }
  return parseLockfileSnapshot({
    pnpmLockText: rootLock,
    packageLockText: null,
    unsupportedLockName: null,
    importerPrefix: prefix,
  });
}

function loadLockfileFromCommit(
  root: string,
  commitSha: string,
  treePaths: readonly string[],
  authoritativeLockfile: AuthoritativeLockfile | null,
): LockfileSnapshot {
  const pathSet = new Set(treePaths);
  const pnpmLockText = pathSet.has("pnpm-lock.yaml")
    ? gitShowOptionalAtCommit(root, commitSha, "pnpm-lock.yaml")
    : null;
  const packageLockText = pathSet.has("package-lock.json")
    ? gitShowOptionalAtCommit(root, commitSha, "package-lock.json")
    : null;
  const unsupported = detectUnsupportedLockInSet(pathSet);
  if (
    authoritativeLockfile === null &&
    pnpmLockText === null &&
    packageLockText === null &&
    unsupported === null
  ) {
    const ancestor = loadAncestorPnpmLockFromCommit(root, commitSha);
    if (ancestor !== null) {
      return ancestor;
    }
  }
  return parseLockfileSnapshot({
    pnpmLockText,
    packageLockText,
    unsupportedLockName: unsupported,
    authoritativeLockfile,
  });
}

function filterDisabledRules(
  findings: readonly Finding[],
  disabledRules: readonly string[],
): readonly Finding[] {
  if (disabledRules.length === 0) {
    return findings;
  }
  const disabledSet = new Set(disabledRules);
  return findings.filter((item) => item.blocking || !disabledSet.has(item.rule));
}

function runChecksOnDiscovered(input: ScanExecutionInput): ScanReport {
  const { discovered, readText, config, lockfile, initialFindings, todayIso } = input;
  const findings: Finding[] = [...initialFindings, ...discovered.findings];
  for (const lock of [lockfile, lockfile.secondary]) {
    if (!lock?.parseError) continue;
    findings.push(
      createFinding({
        rule: "conflicting-lockfiles",
        path: lock.filePath ?? ".",
        line: 1,
        blocking: true,
        message: lock.parseError,
      }),
    );
  }
  const list = manifests(config, readText);
  findings.push(...scriptFilters(list, config, readText));
  const policy = input.policyRead === readText ? [] : manifests(config, input.policyRead);
  const graph = productionGraph(input, [...list, ...policy], findings);
  const { resolver, production, sources, tests, all } = graph;
  findings.push(...untypedFindings(input, sources));

  for (const parsed of sources) {
    findings.push(...checkComments(parsed, config));
    findings.push(...checkFileStructure(parsed, config, false));
    findings.push(...checkEscapes(parsed, config));
    findings.push(...checkImportsAndLayers(parsed, config, resolver));
    findings.push(...checkProdTestDetection(parsed));
    if (!discovered.testFiles.includes(parsed.relPath))
      findings.push(...sourceScriptFilters(parsed));
  }

  findings.push(...checkDuplicateBlocks(sources, config));
  findings.push(...checkShims(all, config, lockfile, todayIso, resolver));
  findings.push(...checkReactGuardrails(sources, config));

  for (const parsed of tests) {
    const isProduction = production.has(parsed.relPath);
    if (!isProduction) {
      findings.push(...checkFileStructure(parsed, config, true));
      findings.push(
        ...checkEscapes(parsed, config).filter((f) => f.rule === "no-ambient-escape-outside-shims"),
      );
    }
    findings.push(...checkTestIntegrity(parsed, config, isProduction));
  }

  const filtered = filterDisabledRules(findings, config.disabledRules).toSorted(
    (a, b) => a.path.localeCompare(b.path) || a.line - b.line || a.rule.localeCompare(b.rule),
  );

  return {
    findings: filtered,
    sourceFileCount: production.size,
    testFileCount: discovered.testFiles.length,
    unsupportedFiles: discovered.unsupportedFiles,
  };
}

/**
 * Scan the live working tree on disk against the provided policy.
 */
export function scanWorkingTree(
  root: string,
  config: SlopGuardConfig,
  todayIso: string = new Date().toISOString().slice(0, 10),
  baseSha?: string | null,
): ScanReport {
  const readText = diskReader(root);
  const policy = config.policySha;
  return runChecksOnDiscovered({
    policyRead: policy ? (file) => gitShowOptionalAtCommit(root, policy, file) : readText,
    root,
    inventory: findUnscannedCodeFiles(root, config),
    baseFiles: baseSha ? new Set(listGitTreeFiles(root, baseSha)) : undefined,
    discovered: discoverFilesOnDisk(root, config),
    readText,
    config,
    lockfile: loadLockfileFromDisk(root, config.authoritativeLockfile),
    initialFindings: [
      ...checkShadowToolConfigsOnDisk(root, config),
      ...checkTrackedGitignoredFiles(root),
    ],
    todayIso,
  });
}

/**
 * Scan an immutable git commit tree snapshot using that revision's own files and lockfile.
 */
export function scanGitCommit(
  root: string,
  commitSha: string,
  config: SlopGuardConfig,
  todayIso: string = new Date().toISOString().slice(0, 10),
): ScanReport {
  const treePaths = listGitTreeFiles(root, commitSha);
  const readCommitText = (relPath: string): string | null =>
    gitShowOptionalAtCommit(root, commitSha, relPath);
  const policy = config.policySha;
  return runChecksOnDiscovered({
    inventory: treePaths,
    policyRead:
      policy === commitSha
        ? readCommitText
        : policy
          ? (file) => gitShowOptionalAtCommit(root, policy, file)
          : diskReader(root),
    discovered: partitionTreeFiles(treePaths, config, readCommitText),
    readText: readCommitText,
    config,
    lockfile: loadLockfileFromCommit(root, commitSha, treePaths, config.authoritativeLockfile),
    initialFindings: checkShadowToolConfigsInTree(treePaths, config),
    todayIso,
  });
}

function untypedFindings(input: ScanExecutionInput, parsedSources: readonly ParsedSource[]) {
  const { config, discovered } = input;
  const untyped = new Set(discovered.sourceJsFiles);
  for (const file of parsedSources) {
    if (!JS_EXTENSIONS.has(path.extname(file.relPath).toLowerCase())) continue;
    if (
      !config.allowedJsPaths.some((p) =>
        p.endsWith("/") ? file.relPath.startsWith(p) : p === file.relPath,
      )
    )
      untyped.add(file.relPath);
    if (
      input.baseFiles &&
      !input.baseFiles.has(file.relPath) &&
      !untyped.has(file.relPath) &&
      !config.allowedJsPaths.includes(file.relPath) &&
      !compilerChecked(file)
    )
      untyped.add(file.relPath);
  }
  return checkUntypedJsInSrc([...untyped], config);
}

function diskReader(root: string) {
  const base = fs.realpathSync(root);
  return (rel: string) => {
    const full = path.resolve(base, rel);
    if (
      !full.startsWith(base + path.sep) ||
      !fs.lstatSync(full, { throwIfNoEntry: false })?.isFile() ||
      fs.realpathSync(full) !== full
    )
      return null;
    return fs.readFileSync(full, "utf8");
  };
}
