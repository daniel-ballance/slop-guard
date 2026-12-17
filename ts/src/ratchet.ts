/**
 * Git-base differential ratchet, rename tracking, 1-to-1 per-entity metric ceilings, and waiver expiry.
 */

import fs from "node:fs";
import path from "node:path";
import { checkProtectedConfigChanges } from "./checks/configs.ts";
import { isUnderAny, type SlopGuardConfig, type Waiver } from "./config.ts";
import {
  createFinding,
  findingToDict,
  ratchetKey,
  type Finding,
  type FindingRecord,
} from "./findings.ts";
import { gitDiffRenames, GitTrustError, resolveMergeBase } from "./git.ts";
import { scanGitCommit, scanWorkingTree } from "./scan.ts";

export interface CheckOptions {
  readonly baseRef?: string | null;
  readonly todayIso?: string;
  readonly protectConfigs?: boolean;
  readonly allowConfigChanges?: boolean;
}

export interface CheckResult {
  readonly ok: boolean;
  readonly violations: readonly Finding[];
  readonly grandfatheredCount: number;
  readonly resolvedCount: number;
  readonly waivedCount: number;
  readonly baseSha: string | null;
  readonly policySha: string | null;
  readonly unsupportedFiles: readonly string[];
  readonly bootstrapPolicyWarning: boolean;
}

export interface CheckPayload {
  readonly ok: boolean;
  readonly violation_count: number;
  readonly violations: readonly FindingRecord[];
  readonly base_sha: string | null;
  readonly policy_sha: string | null;
  readonly grandfathered_count: number;
  readonly resolved_count: number;
  readonly waived_count: number;
  readonly unsupported_files: readonly string[];
  gates?: Record<string, unknown>;
}

function applyWaivers(
  findings: readonly Finding[],
  waivers: readonly Waiver[],
  todayIso: string,
): { readonly kept: readonly Finding[]; readonly waivedCount: number } {
  const activeWaivers: Waiver[] = [];
  const expiredFindings: Finding[] = [];

  for (const waiver of waivers) {
    if (todayIso > waiver.expires) {
      expiredFindings.push(
        createFinding({
          rule: "waiver-expired",
          path: "waivers.toml",
          line: 1,
          blocking: true,
          symbol: `${waiver.rule}:${waiver.path}`,
          message: `Waiver for '${waiver.rule}' on '${waiver.path}' expired on ${waiver.expires} (today ${todayIso}).`,
        }),
      );
      continue;
    }
    activeWaivers.push(waiver);
  }

  const kept: Finding[] = [...expiredFindings];
  let waivedCount = 0;

  for (const finding of findings) {
    if (finding.blocking) {
      kept.push(finding);
      continue;
    }
    const matched = activeWaivers.some(
      (waiver) => waiver.rule === finding.rule && isUnderAny(finding.path, [waiver.path]),
    );
    if (matched) {
      waivedCount += 1;
    } else {
      kept.push(finding);
    }
  }

  return { kept, waivedCount };
}

interface BaseMetricSlot {
  readonly ceiling: number;
  consumed: boolean;
  worsened: boolean;
}

function buildBaseIndex(findings: readonly Finding[]): {
  readonly counts: Map<string, number>;
  readonly metricSlots: Map<string, BaseMetricSlot[]>;
} {
  const counts = new Map<string, number>();
  const metricSlots = new Map<string, BaseMetricSlot[]>();
  for (const finding of findings) {
    if (finding.blocking) {
      continue;
    }
    const key = ratchetKey(finding);
    if (finding.metricValue !== null) {
      const slots = metricSlots.get(key) ?? [];
      slots.push({ ceiling: finding.metricValue, consumed: false, worsened: false });
      metricSlots.set(key, slots);
      continue;
    }
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  for (const slots of metricSlots.values()) {
    slots.sort((a, b) => a.ceiling - b.ceiling);
  }
  return { counts, metricSlots };
}

function matchMetricFinding(
  metricValue: number,
  slots: BaseMetricSlot[] | undefined,
): "grandfathered" | "violation" {
  if (slots === undefined) {
    return "violation";
  }
  const fit = slots.find((slot) => !slot.consumed && metricValue <= slot.ceiling);
  if (fit !== undefined) {
    fit.consumed = true;
    return "grandfathered";
  }
  const grown = slots.find((slot) => !slot.consumed && !slot.worsened);
  if (grown !== undefined) {
    grown.worsened = true;
  }
  return "violation";
}

function countResolvedBaseItems(
  remainingCounts: ReadonlyMap<string, number>,
  metricSlots: ReadonlyMap<string, readonly BaseMetricSlot[]>,
): number {
  let resolvedCount = 0;
  for (const leftover of remainingCounts.values()) {
    resolvedCount += leftover;
  }
  for (const slots of metricSlots.values()) {
    for (const slot of slots) {
      if (!slot.consumed && !slot.worsened) {
        resolvedCount += 1;
      }
    }
  }
  return resolvedCount;
}

function diffFindingsAgainstBase(
  headFindings: readonly Finding[],
  baseFindings: readonly Finding[],
  renameMap: ReadonlyMap<string, string>,
): {
  readonly violations: readonly Finding[];
  readonly grandfatheredCount: number;
  readonly resolvedCount: number;
} {
  const baseIndex = buildBaseIndex(baseFindings);
  const remainingCounts = new Map(baseIndex.counts);
  const violations: Finding[] = [];
  let grandfatheredCount = 0;

  for (const finding of headFindings) {
    if (finding.blocking) {
      violations.push(finding);
      continue;
    }
    const key = ratchetKey(finding, renameMap.get(finding.path) ?? finding.path);
    if (finding.metricValue !== null) {
      const outcome = matchMetricFinding(finding.metricValue, baseIndex.metricSlots.get(key));
      if (outcome === "grandfathered") {
        grandfatheredCount += 1;
      } else {
        violations.push(finding);
      }
      continue;
    }
    const available = remainingCounts.get(key) ?? 0;
    if (available > 0) {
      remainingCounts.set(key, available - 1);
      grandfatheredCount += 1;
    } else {
      violations.push(finding);
    }
  }

  return {
    violations,
    grandfatheredCount,
    resolvedCount: countResolvedBaseItems(remainingCounts, baseIndex.metricSlots),
  };
}

function normalizeBaseRef(options: CheckOptions): string | null {
  const trimmed = options.baseRef?.trim() ?? "";
  if (trimmed.length === 0) {
    if (options.protectConfigs === true) {
      throw new GitTrustError("--protect-configs requires --base <git-ref> to evaluate diff.");
    }
    return null;
  }
  return trimmed;
}

/**
 * Evaluate working tree against policy, waivers, optional protected-config diff, and `--base` ratchet.
 */
export function evaluateCheck(
  root: string,
  config: SlopGuardConfig,
  options: CheckOptions = {},
): CheckResult {
  const todayIso = options.todayIso ?? new Date().toISOString().slice(0, 10);
  const baseRef = normalizeBaseRef(options);
  const headScan = scanWorkingTree(root, config, todayIso);
  const baseSha = baseRef !== null ? resolveMergeBase(root, baseRef) : null;
  const extraBlocking =
    baseSha !== null && options.protectConfigs === true && options.allowConfigChanges !== true
      ? checkProtectedConfigChanges(root, baseSha, config)
      : [];

  const { kept: afterWaivers, waivedCount } = applyWaivers(
    [...extraBlocking, ...headScan.findings],
    config.waivers,
    todayIso,
  );

  const bootstrapPolicyWarning =
    config.policySha !== null &&
    !config.policyFilePresentAtRef &&
    fs.existsSync(path.join(root, "slop-guard.toml"));

  if (baseSha === null) {
    return {
      ok: afterWaivers.length === 0,
      violations: afterWaivers,
      grandfatheredCount: 0,
      resolvedCount: 0,
      waivedCount,
      baseSha: null,
      policySha: config.policySha,
      unsupportedFiles: headScan.unsupportedFiles,
      bootstrapPolicyWarning,
    };
  }

  const baseScan = scanGitCommit(root, baseSha, config, todayIso);
  const diff = diffFindingsAgainstBase(
    afterWaivers,
    baseScan.findings,
    gitDiffRenames(root, baseSha),
  );
  return {
    ok: diff.violations.length === 0,
    violations: diff.violations,
    grandfatheredCount: diff.grandfatheredCount,
    resolvedCount: diff.resolvedCount,
    waivedCount,
    baseSha,
    policySha: config.policySha,
    unsupportedFiles: headScan.unsupportedFiles,
    bootstrapPolicyWarning,
  };
}

/**
 * Convert a CheckResult into Python-compatible JSON payload.
 */
export function checkResultToPayload(result: CheckResult): CheckPayload {
  return {
    ok: result.ok,
    violation_count: result.violations.length,
    violations: result.violations.map((item) => findingToDict(item)),
    base_sha: result.baseSha,
    policy_sha: result.policySha,
    grandfathered_count: result.grandfatheredCount,
    resolved_count: result.resolvedCount,
    waived_count: result.waivedCount,
    unsupported_files: result.unsupportedFiles,
  };
}
