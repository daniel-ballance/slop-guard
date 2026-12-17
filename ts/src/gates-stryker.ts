/**
 * Stryker JSON mutation gate with strict schema validation, total-denominator accounting, and exact domain coverage.
 */

import fs from "node:fs";
import path from "node:path";
import { isUnderAny, normalizeRelPath, type SlopGuardConfig } from "./config.ts";
import { createFinding, type Finding } from "./findings.ts";
import { getNodeArrayProp, getNodeProp, isRecord, parseSource, type AstNode } from "./syntax.ts";

export interface StrykerSummary {
  readonly killed: number;
  readonly timeout: number;
  readonly survived: number;
  readonly noCoverage: number;
  readonly compileError: number;
  readonly runtimeError: number;
  readonly ignored: number;
  readonly pending: number;
  readonly total: number;
  readonly score: number;
}

type MutantBucket = keyof Omit<StrykerSummary, "total" | "score">;

const EMPTY_COUNTS: Record<MutantBucket, number> = {
  killed: 0,
  timeout: 0,
  survived: 0,
  noCoverage: 0,
  compileError: 0,
  runtimeError: 0,
  ignored: 0,
  pending: 0,
};

const EMPTY_STRYKER: StrykerSummary = { ...EMPTY_COUNTS, total: 0, score: 0 };

const STATUS_TO_BUCKET: Readonly<Record<string, MutantBucket>> = {
  Killed: "killed",
  Timeout: "timeout",
  Survived: "survived",
  NoCoverage: "noCoverage",
  CompileError: "compileError",
  RuntimeError: "runtimeError",
  Ignored: "ignored",
  Pending: "pending",
};

function strykerError(filePath: string, message: string): Finding {
  return createFinding({
    rule: "stryker-gate-failed",
    path: filePath,
    line: 1,
    blocking: true,
    message,
  });
}

function normalizeStrykerFileKey(rawKey: string, repoRoot: string | null): string {
  const posixKey = rawKey.replaceAll("\\", "/");
  if (repoRoot !== null) {
    const absRoot = path.resolve(repoRoot).replaceAll("\\", "/").replace(/\/+$/, "");
    if (posixKey.startsWith(`${absRoot}/`)) {
      return normalizeRelPath(posixKey.slice(absRoot.length + 1));
    }
  }
  return normalizeRelPath(posixKey);
}

function checkReportedSourceFreshness(
  normKey: string,
  fileEntry: Record<string, unknown>,
  repoRoot: string | null,
  findings: Finding[],
): void {
  if (repoRoot === null || typeof fileEntry["source"] !== "string") {
    return;
  }
  const absPath = path.join(repoRoot, normKey);
  if (!fs.existsSync(absPath) || !fs.statSync(absPath).isFile()) {
    return;
  }
  if (fs.readFileSync(absPath, "utf8") !== fileEntry["source"]) {
    findings.push(
      strykerError(
        normKey,
        `Stryker report source snapshot for '${normKey}' does not match current working tree file.`,
      ),
    );
  }
}

function tallyFileMutants(
  mutants: readonly unknown[],
  normKey: string,
  reportPath: string,
  counts: Record<MutantBucket, number>,
  findings: Finding[],
): number {
  let validFileMutants = 0;
  for (const mutant of mutants) {
    if (!isRecord(mutant) || typeof mutant["status"] !== "string") {
      findings.push(
        strykerError(
          reportPath,
          `Malformed Stryker mutant record in '${normKey}': missing string \`status\`.`,
        ),
      );
      continue;
    }
    const status = mutant["status"];
    if (!Object.hasOwn(STATUS_TO_BUCKET, status)) {
      findings.push(
        strykerError(reportPath, `Unexpected Stryker mutant status '${status}' in '${normKey}'.`),
      );
      continue;
    }
    const bucket = STATUS_TO_BUCKET[status];
    if (bucket !== undefined) {
      counts[bucket] += 1;
      validFileMutants += 1;
    }
  }
  return validFileMutants;
}

function tallyStrykerFiles(
  filesMap: Record<string, unknown>,
  reportPath: string,
  repoRoot: string | null,
  findings: Finding[],
): { readonly summary: StrykerSummary; readonly mutantCountsByFile: ReadonlyMap<string, number> } {
  const counts: Record<MutantBucket, number> = { ...EMPTY_COUNTS };
  const mutantCountsByFile = new Map<string, number>();

  for (const [fileKey, fileEntry] of Object.entries(filesMap)) {
    const normKey = normalizeStrykerFileKey(fileKey, repoRoot);
    if (!isRecord(fileEntry) || !Array.isArray(fileEntry["mutants"])) {
      findings.push(
        strykerError(
          reportPath,
          `Malformed Stryker entry for '${normKey}': expected object with \`mutants\` array.`,
        ),
      );
      continue;
    }
    checkReportedSourceFreshness(normKey, fileEntry, repoRoot, findings);
    const validCount = tallyFileMutants(
      fileEntry["mutants"],
      normKey,
      reportPath,
      counts,
      findings,
    );
    mutantCountsByFile.set(normKey, validCount);
  }

  const total = Object.values(counts).reduce((acc, n) => acc + n, 0);
  const detected = counts.killed + counts.timeout;
  const score = total > 0 && Number.isFinite(total) ? detected / total : 0;
  return { summary: { ...counts, total, score }, mutantCountsByFile };
}

function checkStrykerOutcomeCounts(
  summary: StrykerSummary,
  reportPath: string,
  findings: Finding[],
): void {
  if (summary.compileError > 0 || summary.runtimeError > 0 || summary.pending > 0) {
    findings.push(
      strykerError(
        reportPath,
        `Stryker reported invalid outcomes: CompileError=${String(summary.compileError)}, RuntimeError=${String(summary.runtimeError)}, Pending=${String(summary.pending)}.`,
      ),
    );
  }
  if (summary.noCoverage > 0) {
    findings.push(
      strykerError(
        reportPath,
        `Stryker reported ${String(summary.noCoverage)} uncovered mutant(s); domain code must have 100% mutant coverage.`,
      ),
    );
  }
  if (summary.ignored > 0) {
    findings.push(
      strykerError(
        reportPath,
        `Stryker reported ${String(summary.ignored)} ignored mutant(s); Stryker disable directives are banned.`,
      ),
    );
  }
}

function validateStrykerThresholds(
  summary: StrykerSummary,
  reportPath: string,
  minScore: number,
  findings: Finding[],
): void {
  if (!Number.isFinite(minScore) || minScore <= 0 || minScore > 1) {
    findings.push(
      strykerError(
        reportPath,
        `Invalid Stryker minimum score floor: ${String(minScore)} (must be in (0, 1]).`,
      ),
    );
  }
  if (!Number.isFinite(summary.total) || summary.total === 0) {
    findings.push(strykerError(reportPath, "Stryker report contains zero valid mutants."));
  } else if (summary.killed === 0) {
    findings.push(
      strykerError(
        reportPath,
        "Stryker report contains zero Killed mutants (timeouts alone do not pass).",
      ),
    );
  }
  checkStrykerOutcomeCounts(summary, reportPath, findings);
  if (summary.total > 0 && (!Number.isFinite(summary.score) || summary.score < minScore)) {
    const detected = summary.killed + summary.timeout;
    findings.push(
      strykerError(
        reportPath,
        `Mutation score ${(summary.score * 100).toFixed(2)}% (${String(detected)}/${String(summary.total)}) is below floor ${(minScore * 100).toFixed(2)}%.`,
      ),
    );
  }
}

const TYPE_ONLY_DECLS = new Set(["TSInterfaceDeclaration", "TSTypeAliasDeclaration"]);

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

function validateDomainCoverage(
  mutantCountsByFile: ReadonlyMap<string, number>,
  config: SlopGuardConfig,
  domainSourceFiles: readonly string[],
  repoRoot: string | null,
  findings: Finding[],
): void {
  if (config.domainPaths.length === 0 || domainSourceFiles.length === 0) {
    return;
  }
  for (const rawDomainFile of domainSourceFiles) {
    const domainFile = normalizeRelPath(rawDomainFile);
    if (!isUnderAny(domainFile, config.domainPaths) || isPureTypeOnlyFile(repoRoot, domainFile)) {
      continue;
    }
    const count = mutantCountsByFile.get(domainFile);
    if (count === undefined) {
      findings.push(
        strykerError(
          domainFile,
          `Domain module '${domainFile}' is missing from Stryker mutation report.`,
        ),
      );
    } else if (count === 0) {
      findings.push(
        strykerError(
          domainFile,
          `Executable domain module '${domainFile}' reported zero mutants in Stryker report.`,
        ),
      );
    }
  }
}

/**
 * Evaluate Stryker JSON mutation report using strict schema validation and exact domain scope checks.
 */
export function evaluateStrykerReport(
  reportPath: string,
  minScore: number,
  config: SlopGuardConfig,
  domainSourceFiles: readonly string[] = [],
  repoRoot: string | null = null,
): { readonly summary: StrykerSummary; readonly findings: readonly Finding[] } {
  if (!fs.existsSync(reportPath)) {
    return {
      summary: EMPTY_STRYKER,
      findings: [strykerError(reportPath, `Stryker JSON report not found: '${reportPath}'.`)],
    };
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(fs.readFileSync(reportPath, "utf8"));
  } catch (error: unknown) {
    const msg = error instanceof Error ? error.message : String(error);
    return {
      summary: EMPTY_STRYKER,
      findings: [strykerError(reportPath, `Malformed Stryker JSON report: ${msg}`)],
    };
  }
  if (!isRecord(parsed) || !isRecord(parsed["files"])) {
    return {
      summary: EMPTY_STRYKER,
      findings: [strykerError(reportPath, "Stryker report is missing required `files` mapping.")],
    };
  }

  const findings: Finding[] = [];
  const { summary, mutantCountsByFile } = tallyStrykerFiles(
    parsed["files"],
    reportPath,
    repoRoot,
    findings,
  );
  validateStrykerThresholds(summary, reportPath, minScore, findings);
  validateDomainCoverage(mutantCountsByFile, config, domainSourceFiles, repoRoot, findings);
  return { summary, findings };
}
