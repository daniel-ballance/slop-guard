/**
 * Normalized diagnostic findings matching Python slop-guard's JSON and ratchet contract.
 */

import { createHash } from "node:crypto";
import { RULE_CATALOG, type RuleDoc } from "./rule-catalog.ts";

export { RULE_CATALOG, type RuleDoc };

export interface Finding {
  readonly previous?: number;
  readonly target?: number;
  readonly reason?: string;
  readonly change?: string;
  readonly rule: string;
  readonly path: string;
  readonly line: number;
  readonly message: string;
  readonly symbol: string;
  readonly fingerprint: string;
  readonly metricValue: number | null;
  readonly blocking: boolean;
}

export interface FindingInput {
  readonly rule: string;
  readonly path: string;
  readonly line: number;
  readonly message: string;
  readonly symbol?: string;
  readonly fingerprint?: string;
  readonly metricValue?: number | null;
  readonly blocking?: boolean;
}

export interface FindingRecord {
  readonly fails_check: boolean;
  readonly grandfatherable: boolean;
  readonly actor: string;
  readonly reason: string;
  readonly change: string | null;
  readonly previous: number | null;
  readonly target: number | null;
  readonly ceiling: number | null;
  readonly delta: number | null;
  readonly rule: string;
  readonly path: string;
  readonly line: number;
  readonly symbol: string;
  readonly fingerprint: string;
  readonly metric_value: number | null;
  readonly blocking: boolean;
  readonly message: string;
}

/**
 * Construct a normalized immutable Finding with defaults matching Python slop-guard.
 */
export function createFinding(input: FindingInput): Finding {
  const catalogEntry = RULE_CATALOG[input.rule];
  const defaultBlocking = catalogEntry !== undefined ? !catalogEntry.grandfatherable : false;
  return {
    rule: input.rule,
    path: input.path,
    line: input.line,
    message: input.message,
    symbol: input.symbol ?? "",
    fingerprint: input.fingerprint
      ? createHash("sha256").update(input.fingerprint).digest("hex")
      : "",
    metricValue: input.metricValue ?? null,
    blocking: input.blocking ?? defaultBlocking,
  };
}

/**
 * Render a concise diagnostic string matching Python slop-guard output.
 */
export function formatFinding(finding: Finding, width = 12): string {
  const digest = finding.fingerprint ? " [" + finding.fingerprint.slice(0, width) + "]" : "";
  const loc = `${finding.path}:${String(finding.line)}`;
  const sym = finding.symbol.length > 0 ? ` (${finding.symbol})` : "";
  return `${loc}${sym}: [${finding.rule}] ${finding.message}${digest}`;
}

/**
 * Serialize a Finding into Python-compatible snake_case JSON shape.
 */
export function findingToDict(finding: Finding): FindingRecord {
  return {
    rule: finding.rule,
    fails_check: true,
    grandfatherable: !finding.blocking,
    actor: nextActor(finding),
    reason: finding.reason ?? (finding.blocking ? "mandatory" : "new"),
    change: finding.change ?? null,
    previous: finding.previous ?? null,
    target: finding.target ?? null,
    ceiling: finding.previous ?? finding.target ?? null,
    delta:
      finding.previous !== undefined && finding.metricValue !== null
        ? finding.metricValue - finding.previous
        : null,
    path: finding.path,
    line: finding.line,
    symbol: finding.symbol,
    fingerprint: finding.fingerprint,
    metric_value: finding.metricValue,
    blocking: finding.blocking,
    message: finding.message,
  };
}

/**
 * Compute line-independent identity key for differential ratcheting.
 */
export function ratchetKey(finding: Finding, canonicalPath?: string): string {
  const resolvedPath = canonicalPath ?? finding.path;
  const fp = finding.metricValue !== null ? "" : finding.fingerprint;
  return JSON.stringify([finding.rule, resolvedPath, finding.symbol, fp]);
}

export function displayWidth(findings: readonly Finding[]): number {
  const digests = [...new Set(findings.map((f) => f.fingerprint))].toSorted();
  let width = 12;
  for (const [i, value] of digests.entries()) {
    const prior = digests[i - 1];
    if (!prior) continue;
    while (value.slice(0, width) === prior.slice(0, width)) width++;
  }
  return width;
}

function nextActor(f: Finding) {
  if (f.reason === "upstream_only" || f.reason === "invalid_proposal") return "author";
  return f.rule === "protected-config-modified" ? "owner" : "author";
}
