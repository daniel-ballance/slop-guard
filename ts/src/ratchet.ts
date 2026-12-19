/**
 * Git-base differential ratchet, rename tracking, 1-to-1 per-entity metric ceilings, and waiver expiry.
 */

import { reuseParses } from "./syntax.ts";
import fs from "node:fs";
import { selectPolicy, type PolicySelection } from "./config-selection.ts";
import { isUnderAny, type SlopGuardConfig, type Waiver } from "./config.ts";
import {
  createFinding,
  findingToDict,
  ratchetKey,
  type Finding,
  type FindingRecord,
} from "./findings.ts";
import { gitDiffRenames } from "./git.ts";
import type { DiscoveredFiles } from "./files.ts";
import { scanGitCommit, scanWorkingTree } from "./scan.ts";

export interface CheckOptions {
  readonly baseRef?: string | null;
  readonly todayIso?: string;
  readonly protectConfigs?: boolean;
}

export interface CheckResult extends PolicySelection {
  readonly discovered: DiscoveredFiles;
  readonly ok: boolean;
  readonly violations: readonly Finding[];
  readonly grandfatheredCount: number;
  readonly resolvedCount: number;
  readonly waivedCount: number;
  readonly unsupportedFiles: readonly string[];
}

export interface CheckPayload {
  readonly ok: boolean;
  readonly violation_count: number;
  readonly violations: readonly FindingRecord[];
  readonly base_sha: string | null;
  readonly policy_source: PolicySelection["policySource"];
  readonly base_policy_missing: boolean;
  readonly config_changes_allowed: readonly string[];
  readonly policy_sha: string | null;
  readonly grandfathered_count: number;
  readonly resolved_count: number;
  readonly waived_count: number;
  readonly unsupported_files: readonly string[];
  gates?: Record<string, unknown>;
}

function withTarget(f: Finding, c: SlopGuardConfig): Finding {
  const thresholds: Record<string, number> = {
    "max-function-loc": c.maxFunctionLoc,
    "max-file-loc": c.maxFileLoc,
    "max-test-file-loc": c.maxTestFileLoc,
    "max-nesting-depth": c.maxNestingDepth,
    "max-class-methods": c.maxPublicMethods,
    "shim-budget-exceeded": c.maxShimFiles,
    "hooks-budget-exceeded": c.maxHooksFiles,
  };
  const target = thresholds[f.rule];
  return target === undefined ? f : { ...f, target };
}

function applyWaivers(
  findings: readonly Finding[],
  waivers: readonly Waiver[],
  todayIso: string,
): { readonly kept: readonly Finding[]; readonly waivedCount: number } {
  const activeWaivers: Waiver[] = [];
  const expiredFindings: Finding[] = [];

  for (const waiver of waivers) {
    if (todayIso >= waiver.expires) {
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
): "grandfathered" | number | null {
  if (slots === undefined) {
    return null;
  }
  const fit = slots.find((slot) => !slot.consumed && metricValue <= slot.ceiling);
  if (fit !== undefined) {
    fit.consumed = true;
    return "grandfathered";
  }
  const grown = slots.find((slot) => !slot.consumed && !slot.worsened);
  if (grown !== undefined) {
    grown.worsened = true;
    if (slots.length === 1) return grown.ceiling;
  }
  return null;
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

function metricFailure(finding: Finding, current: number, previous: number | null) {
  if (previous === null)
    return {
      ...finding,
      reason: "unmatched",
      message: finding.message + " No unique unused allowance matched this entity.",
    };
  const message =
    finding.message +
    " " +
    String(previous) +
    " → " +
    String(current) +
    " (+" +
    String(current - previous) +
    "). Keep this change at or below " +
    String(previous) +
    ".";
  return { ...finding, previous, reason: "growth", message };
}

export function diffFindingsAgainstBase(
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
        violations.push(metricFailure(finding, finding.metricValue, outcome));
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

/**
 * Evaluate working tree against policy, waivers, optional protected-config diff, and `--base` ratchet.
 */
export function evaluateCheck(
  target: string,
  localConfig?: SlopGuardConfig,
  options: CheckOptions = {},
): CheckResult {
  return reuseParses(() => compareTrees(target, localConfig, options));
}

function compareTrees(
  target: string,
  localConfig: SlopGuardConfig | undefined,
  options: CheckOptions,
): CheckResult {
  const root = fs.realpathSync(target);
  const todayIso = options.todayIso ?? new Date().toISOString().slice(0, 10);
  const { policy, blocking: extraBlocking, visibility } = selectPolicy(root, localConfig, options);
  const { config, baseSha } = policy;
  const headScan = scanWorkingTree(root, config, todayIso, baseSha, visibility);

  const { kept: afterWaivers, waivedCount } = applyWaivers(
    [...extraBlocking, ...headScan.findings],
    config.waivers,
    todayIso,
  );

  if (baseSha === null) {
    return {
      ok: afterWaivers.length === 0,
      violations: afterWaivers,
      grandfatheredCount: 0,
      resolvedCount: 0,
      waivedCount,
      ...policy,
      discovered: headScan.discovered,
      unsupportedFiles: headScan.unsupportedFiles,
    };
  }

  const baseScan = scanGitCommit(root, baseSha, config, todayIso);
  const diff = diffFindingsAgainstBase(
    afterWaivers,
    applyWaivers(baseScan.findings, config.waivers, todayIso).kept,
    gitDiffRenames(root, baseSha),
  );
  return {
    ok: diff.violations.length === 0,
    violations: diff.violations.map((f) => withTarget(f, config)),
    grandfatheredCount: diff.grandfatheredCount,
    resolvedCount: diff.resolvedCount,
    waivedCount,
    ...policy,
    discovered: headScan.discovered,
    unsupportedFiles: headScan.unsupportedFiles,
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
    policy_source: result.policySource,
    config_changes_allowed: result.configChangesAllowed,
    base_policy_missing: result.basePolicyMissing,
    grandfathered_count: result.grandfatheredCount,
    resolved_count: result.resolvedCount,
    waived_count: result.waivedCount,
    unsupported_files: result.unsupportedFiles,
  };
}
