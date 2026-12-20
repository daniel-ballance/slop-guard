import fs from "node:fs";
import path from "node:path";
import type { SlopGuardConfig } from "./config.ts";
import type { DiscoveredFiles } from "./files.ts";
import type { Finding } from "./findings.ts";
import { evaluateConformance } from "./gates-conformance.ts";
import { evaluateJunitXml, type JunitSummary } from "./gates-junit.ts";
import { evaluateStrykerReport } from "./gates-stryker.ts";

export { evaluateJunitXml, type JunitSummary };
export { evaluateStrykerReport, type StrykerSummary } from "./gates-stryker.ts";

interface GateArgs {
  readonly conformanceReport: string[] | undefined;
  readonly conformanceBase: string | null;
  readonly conformanceApproved?: boolean;
  readonly junit: string[] | undefined;
  readonly minTestsRaw: string[] | undefined;
  readonly strykerReport: string[] | undefined;
  readonly strykerMinScoreRaw: string[] | undefined;
}

function minimum(raw: string): number {
  const value = Number(raw);
  if (!/^\d+$/.test(raw.trim()) || !Number.isSafeInteger(value) || value < 1)
    throw new Error("Invalid --min-tests value: " + raw);
  return value;
}

function score(raw: string): number {
  const value = Number(raw);
  if (!/^\d+(?:\.\d+)?$/.test(raw.trim()) || value <= 0 || value > 1)
    throw new Error("Invalid --stryker-min-score value: " + raw);
  return value;
}

function reportFile(root: string, name: string, seen: Set<string>, latest: number) {
  const file = path.resolve(root, name);
  const stats = fs.statSync(file, { throwIfNoEntry: false, bigint: true });
  if (!name.trim() || !stats?.isFile()) throw new Error("Expected a JUnit report file: " + file);
  const id = String(stats.dev) + ":" + String(stats.ino);
  if (seen.has(id)) throw new Error("Duplicate --junit report: " + name);
  seen.add(id);
  if (Number(stats.mtimeNs) / 1e6 < latest)
    console.error("warning: JUnit report " + name + " is older than the newest test file.");
  return file;
}

export function runOptionalGates(
  root: string,
  config: SlopGuardConfig,
  inventory: DiscoveredFiles,
  args: GateArgs,
) {
  const gatePayload: Record<string, unknown> = {};
  const findings: Finding[] = [];
  const { junit, minTestsRaw, strykerReport, strykerMinScoreRaw, conformance } = validateArgs(args);
  if (conformance !== undefined) {
    const gate = evaluateConformance(
      root,
      path.resolve(root, conformance),
      args.conformanceBase,
      args.conformanceApproved ?? false,
    );
    gatePayload["conformance"] = gate.summary;
    findings.push(...gate.findings);
  }
  if (!junit.length && !strykerReport.length) return { gatePayload, findings };
  const seen = new Set<string>();
  const reports = new Map<string, JunitSummary>();
  const tests = new Set(inventory.testFiles.map((f) => path.resolve(root, f)));
  let latest = 0;
  for (const f of tests) latest = Math.max(latest, fs.statSync(f).mtimeMs);
  for (const [i, name] of junit.entries()) {
    const file = reportFile(root, name, seen, latest);
    const gate = evaluateJunitXml(file, minimum(minTestsRaw[i] ?? "1"), { root, tests });
    const summary = {
      ...gate.summary,
      tests: gate.summary.totalCases,
      executed: gate.summary.executedCases,
      skipped: gate.summary.skippedCases,
      failures: gate.summary.failedCases,
      errors: gate.summary.errorCases,
    };
    reports.set(name, summary);
    findings.push(...gate.findings);
    if (junit.length === 1) gatePayload["junit"] = summary;
  }
  if (junit.length > 1) gatePayload["junit_reports"] = Object.fromEntries(reports);
  if (strykerReport[0] !== undefined) {
    const sources = [
      ...inventory.sourceTsFiles,
      ...inventory.allowedJsFiles,
      ...inventory.sourceJsFiles,
    ];
    const gate = evaluateStrykerReport(
      path.resolve(root, strykerReport[0]),
      score(strykerMinScoreRaw[0] ?? "0.80"),
      config,
      sources,
      root,
    );
    gatePayload["stryker"] = gate.summary;
    findings.push(...gate.findings);
  }
  return { gatePayload, findings };
}

function validateArgs(args: GateArgs) {
  const { junit = [], minTestsRaw = [], strykerReport = [], strykerMinScoreRaw = [] } = args;
  if (minTestsRaw.length && minTestsRaw.length !== junit.length)
    throw new Error("Provide one --min-tests per --junit or omit all floors.");
  if (strykerReport.length > 1 || strykerMinScoreRaw.length > strykerReport.length)
    throw new Error("Provide one --stryker-report with at most one --stryker-min-score.");
  if (args.conformanceReport && args.conformanceReport.length !== 1)
    throw new Error("Specify only one --conformance-report per check");
  return {
    junit,
    minTestsRaw,
    strykerReport,
    strykerMinScoreRaw,
    conformance: args.conformanceReport?.[0],
  };
}
