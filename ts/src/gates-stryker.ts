/**
 * Stryker JSON mutation gate with strict schema validation, total-denominator accounting, and exact domain coverage.
 */

import fs from "node:fs";
import path from "node:path";
import { type SlopGuardConfig } from "./config.ts";
import { createFinding, type Finding } from "./findings.ts";
import { validateDomainCoverage, type FileMutantTally } from "./gates-stryker-domain.ts";
import { isRecord } from "./syntax.ts";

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
  const key = rawKey.replaceAll("\\", "/");
  if (key.split("/").includes("..") || key.includes("\0")) return "..";
  if (repoRoot === null) return path.posix.normalize(key);
  const root = fs.realpathSync(repoRoot);
  const absolute = path.resolve(root, key);
  const file =
    root !== path.resolve(repoRoot) && absolute.startsWith(path.resolve(repoRoot) + path.sep)
      ? path.resolve(root, path.relative(repoRoot, absolute))
      : absolute;
  return path.relative(root, file).replaceAll("\\", "/");
}

function checkReportedSourceFreshness(
  normKey: string,
  fileEntry: Record<string, unknown>,
  repoRoot: string | null,
  inventory: ReadonlySet<string>,
  findings: Finding[],
): boolean {
  if (normKey.split("/").includes("..") || path.isAbsolute(normKey)) {
    findings.push(
      strykerError(normKey, "Stryker report contains path traversal key or external file."),
    );
    return false;
  }
  if (repoRoot === null) return true;
  const absPath = path.resolve(fs.realpathSync(repoRoot), normKey);
  if (
    !inventory.has(normKey) ||
    !fs.lstatSync(absPath, { throwIfNoEntry: false })?.isFile() ||
    fs.realpathSync(absPath) !== absPath
  ) {
    findings.push(
      strykerError(
        normKey,
        "Stryker report references a non-existent working tree file or untrusted path: " + normKey,
      ),
    );
    return false;
  }
  if (
    typeof fileEntry["source"] !== "string" ||
    fs.readFileSync(absPath, "utf8") !== fileEntry["source"]
  ) {
    findings.push(strykerError(normKey, "Missing or stale Stryker source snapshot: " + normKey));
    return false;
  }
  return true;
}

function tallyFileMutants(
  mutants: readonly unknown[],
  normKey: string,
  ids: Set<string>,
  counts: Record<MutantBucket, number>,
  findings: Finding[],
): FileMutantTally {
  let validFileMutants = 0;
  let detectedFileMutants = 0;
  for (const mutant of mutants) {
    if (!isRecord(mutant) || typeof mutant["status"] !== "string") {
      findings.push(
        strykerError(
          normKey,
          `Malformed Stryker mutant record in '${normKey}': missing string \`status\`.`,
        ),
      );
      continue;
    }
    const id = mutant["id"];
    if (typeof id !== "string" || !id.trim() || ids.has(id.trim())) {
      findings.push(strykerError(normKey, "Missing or duplicate Stryker mutant ID."));
      continue;
    }
    ids.add(id.trim());
    const status = mutant["status"];
    if (!Object.hasOwn(STATUS_TO_BUCKET, status)) {
      findings.push(
        strykerError(normKey, `Unexpected Stryker mutant status '${status}' in '${normKey}'.`),
      );
      continue;
    }
    const bucket = STATUS_TO_BUCKET[status];
    if (bucket !== undefined) {
      counts[bucket] += 1;
      validFileMutants += 1;
      if (bucket === "killed" || bucket === "timeout") {
        detectedFileMutants += 1;
      }
    }
  }
  return { total: validFileMutants, detected: detectedFileMutants };
}

function tallyStrykerFiles(
  filesMap: Record<string, unknown>,
  inventory: ReadonlySet<string>,
  repoRoot: string | null,
  findings: Finding[],
): {
  readonly summary: StrykerSummary;
  readonly mutantCountsByFile: ReadonlyMap<string, FileMutantTally>;
} {
  const ids = new Set<string>();
  const counts: Record<MutantBucket, number> = { ...EMPTY_COUNTS };
  const mutantCountsByFile = new Map<string, FileMutantTally>();

  for (const [fileKey, fileEntry] of Object.entries(filesMap)) {
    const normKey = normalizeStrykerFileKey(fileKey, repoRoot);
    if (!isRecord(fileEntry) || !Array.isArray(fileEntry["mutants"])) {
      findings.push(
        strykerError(
          normKey,
          `Malformed Stryker entry for '${normKey}': expected object with \`mutants\` array.`,
        ),
      );
      continue;
    }
    if (mutantCountsByFile.has(normKey)) {
      findings.push(strykerError(normKey, "Duplicate canonical Stryker file key."));
      continue;
    }
    if (!checkReportedSourceFreshness(normKey, fileEntry, repoRoot, inventory, findings)) continue;
    const fileTally = tallyFileMutants(fileEntry["mutants"], normKey, ids, counts, findings);
    mutantCountsByFile.set(normKey, fileTally);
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
    new Set(domainSourceFiles),
    repoRoot,
    findings,
  );
  validateStrykerThresholds(summary, reportPath, minScore, findings);
  validateDomainCoverage({
    mutantCountsByFile,
    config,
    domainSourceFiles,
    repoRoot,
    minScore,
    overallTotal: summary.total,
    findings,
  });
  return { summary, findings };
}
