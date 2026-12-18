/**
 * Domain-scoped Stryker coverage and score verification helpers for `gates-stryker.ts`.
 */

import fs from "node:fs";
import path from "node:path";
import { isUnderAny, normalizeRelPath, type SlopGuardConfig } from "./config.ts";
import { createFinding, type Finding } from "./findings.ts";
import { getNodeArrayProp, getNodeProp, parseSource, type AstNode } from "./syntax.ts";

export interface FileMutantTally {
  readonly total: number;
  readonly detected: number;
}

export interface DomainCoverageInput {
  readonly mutantCountsByFile: ReadonlyMap<string, FileMutantTally>;
  readonly config: SlopGuardConfig;
  readonly domainSourceFiles: readonly string[];
  readonly repoRoot: string | null;
  readonly minScore: number;
  readonly overallTotal: number;
  readonly findings: Finding[];
}

const TYPE_ONLY_DECLS = new Set(["TSInterfaceDeclaration", "TSTypeAliasDeclaration"]);

function strykerDomainError(filePath: string, message: string): Finding {
  return createFinding({
    rule: "stryker-gate-failed",
    path: filePath,
    line: 1,
    blocking: true,
    message,
  });
}

function isTypeOnlyStatement(stmt: AstNode): boolean {
  if (TYPE_ONLY_DECLS.has(stmt.type)) {
    return true;
  }
  if (stmt.type === "ImportDeclaration") {
    return stmt["importKind"] === "type";
  }
  if (stmt.type === "ExportNamedDeclaration") {
    if (stmt["exportKind"] === "type") {
      return true;
    }
    const decl = getNodeProp(stmt, "declaration");
    return decl !== null && TYPE_ONLY_DECLS.has(decl.type);
  }
  return false;
}

function isPureTypeOnlyFile(repoRoot: string | null, relPath: string): boolean {
  if (repoRoot === null) {
    return false;
  }
  const absPath = path.join(repoRoot, relPath);
  if (!fs.existsSync(absPath) || !fs.statSync(absPath).isFile()) {
    return false;
  }
  const parsed = parseSource(relPath, fs.readFileSync(absPath, "utf8"));
  if (parsed.errors.length > 0) {
    return false;
  }
  return getNodeArrayProp(parsed.program, "body").every((stmt) => isTypeOnlyStatement(stmt));
}

/**
 * Verify every executable domain module is covered and meets `minScore` without non-domain padding.
 */
export function validateDomainCoverage(input: DomainCoverageInput): void {
  const {
    mutantCountsByFile,
    config,
    domainSourceFiles,
    repoRoot,
    minScore,
    overallTotal,
    findings,
  } = input;
  if (config.domainPaths.length === 0 || domainSourceFiles.length === 0) {
    return;
  }
  let domainDetected = 0;
  let domainTotal = 0;
  for (const rawDomainFile of domainSourceFiles) {
    const domainFile = normalizeRelPath(rawDomainFile);
    if (!isUnderAny(domainFile, config.domainPaths) || isPureTypeOnlyFile(repoRoot, domainFile)) {
      continue;
    }
    const tally = mutantCountsByFile.get(domainFile);
    if (tally === undefined) {
      findings.push(
        strykerDomainError(
          domainFile,
          `Domain module '${domainFile}' is missing from Stryker mutation report.`,
        ),
      );
    } else if (tally.total === 0) {
      findings.push(
        strykerDomainError(
          domainFile,
          `Executable domain module '${domainFile}' reported zero mutants in Stryker report.`,
        ),
      );
    } else {
      domainDetected += tally.detected;
      domainTotal += tally.total;
    }
  }
  if (domainTotal > 0 && domainTotal < overallTotal && domainDetected / domainTotal < minScore) {
    const domainScore = domainDetected / domainTotal;
    findings.push(
      strykerDomainError(
        config.domainPaths[0] ?? "domain",
        `Domain-scoped mutation score ${(domainScore * 100).toFixed(2)}% (${String(domainDetected)}/${String(domainTotal)}) is below floor ${(minScore * 100).toFixed(2)}% (non-domain files cannot pad domain score).`,
      ),
    );
  }
}
