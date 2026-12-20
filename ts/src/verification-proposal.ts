import path from "node:path";
import { loadConfig, loadWorkingConfig, type SlopGuardConfig } from "./config.ts";
import { discoverFilesOnDisk } from "./files.ts";
import { resolveMergeBase, revParseCommit } from "./git.ts";
import type { CheckResult } from "./ratchet.ts";
import { buildPlan, type Plan } from "./verification-plan.ts";
import type { Verification } from "./verification-policy.ts";

const NEXT_STEP =
  "Land the path mapping with its approval on the base branch first, or keep a baseline area over the source root there, then refresh this plan. Approving this diff does not classify these files.";
const UNKNOWN =
  "Could not determine whether this diff leaves files unclassified. Run slop-guard-ts plan after approval to check.";

export type Additions = Record<string, Record<string, (string | [string, string])[]>>;

function candidatePolicy(root: string): Verification | null {
  try {
    return loadWorkingConfig(root, { workspaceLogLevel: "error" }).verification;
  } catch {
    return null;
  }
}

function extra<T>(base: readonly T[], head: readonly T[]): T[] {
  const seen = new Set(base.map((item) => JSON.stringify(item)));
  return head.filter((item) => {
    const key = JSON.stringify(item);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

function withApprovedAdditions(base: Verification, head: Verification) {
  const proposed = new Map(head.areas.map((area) => [area.id, area]));
  const additions: [string, Additions[string]][] = [];
  const areas = base.areas.map((area) => {
    const other = proposed.get(area.id);
    if (!other) return area;
    const added = {
      paths: extra(area.paths, other.paths),
      tests: extra(area.tests, other.tests),
      checks: extra(area.checks, other.checks),
      gates: extra(area.gates, other.gates),
      regressions: extra(area.regressions, other.regressions).filter(
        ([name]) => !area.regressions.some(([known]) => known === name),
      ),
    };
    const kept = Object.entries(added).filter(([, items]) => items.length);
    if (!kept.length) return area;
    additions.push([area.id, Object.fromEntries(kept)]);
    return {
      ...area,
      selects: added.paths,
      tests: [...area.tests, ...added.tests],
      checks: [...area.checks, ...added.checks],
      gates: [...area.gates, ...added.gates],
      regressions: [...area.regressions, ...added.regressions],
    };
  });
  const report: Additions = Object.fromEntries(additions);
  return { policy: { ...base, areas }, additions: report };
}

const order = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);

const matches = (name: string, prefix: string) =>
  prefix === "." || prefix === name || name.startsWith(prefix + "/");

export function classification(
  unmapped: readonly string[],
  tip: string,
  base: Verification,
  head: Verification | null,
) {
  const known = new Set(base.areas.map((area) => area.id));
  const groups = new Map<string, { scope: string; areas: string[]; files: string[] }>();
  for (const name of unmapped) {
    const hits = (head?.areas ?? []).flatMap((area) =>
      area.paths.filter((prefix) => matches(name, prefix)).map((prefix) => ({ prefix, area })),
    );
    const scope =
      hits.map((hit) => hit.prefix).toSorted((a, b) => a.length - b.length || order(a, b))[0] ??
      path.posix.dirname(name);
    const areas = [...new Set(hits.map((hit) => hit.area.id))].toSorted();
    const key = JSON.stringify([scope, areas]);
    const group = groups.get(key) ?? { scope, areas, files: [] };
    group.files.push(name);
    groups.set(key, group);
  }
  const sorted = [...groups.values()].toSorted(
    (a, b) => order(a.scope, b.scope) || order(a.areas.join("\0"), b.areas.join("\0")),
  );
  const rows = sorted.map(({ scope, areas, files }) => {
    return {
      scope,
      status: areas.length ? "candidate_only" : "absent",
      files,
      candidate_areas: areas,
      new_areas: areas.filter((area) => !known.has(area)),
    };
  });
  return { policy_sha: tip, groups: rows, next: NEXT_STEP };
}

export function classificationErrors(report: ReturnType<typeof classification>): string[] {
  const tip = report.policy_sha.slice(0, 10);
  const errors = report.groups.map((group) => {
    const proposal = group.candidate_areas.length
      ? " The candidate maps them to " +
        group.candidate_areas.join(", ") +
        ". Once approved that selects those requirements, but only the base policy classifies files."
      : "";
    return (
      "Owner classification needed for " +
      String(group.files.length) +
      " file(s) under " +
      group.scope +
      ": " +
      group.files.join(", ") +
      ". No area in the base policy (" +
      tip +
      ") matches." +
      proposal
    );
  });
  return [...errors, NEXT_STEP];
}

export function classify(plan: Plan, config: SlopGuardConfig, head: Verification | null) {
  if (!config.verification.areas.length || !plan.unmapped.length) return null;
  return classification(plan.unmapped, plan.policy_sha, config.verification, head);
}

export function effectivePolicy(root: string, tip: string, result: CheckResult) {
  const base = loadConfig(root, tip);
  const head = candidatePolicy(root);
  if (!head || !result.configChangesAllowed.includes("slop-guard.toml"))
    return { config: base, head, additions: {} as Additions };
  const { policy, additions } = withApprovedAdditions(base.verification, head);
  return { config: { ...base, verification: policy }, head, additions };
}

const merge = (a: readonly string[], b: readonly string[]) => [...new Set([...a, ...b])];

/** Evaluate mutation evidence against what the reviewed base protected, plus approved growth. */
export function baseGateInputs(root: string, base: SlopGuardConfig, result: CheckResult) {
  const reviewed = discoverFilesOnDisk(root, base);
  return {
    config: {
      ...result.config,
      domainPaths: merge(base.domainPaths, result.config.domainPaths),
    },
    inventory: {
      ...result.discovered,
      sourceTsFiles: merge(reviewed.sourceTsFiles, result.discovered.sourceTsFiles),
      allowedJsFiles: merge(reviewed.allowedJsFiles, result.discovered.allowedJsFiles),
      sourceJsFiles: merge(reviewed.sourceJsFiles, result.discovered.sourceJsFiles),
    },
  };
}

export function approvalNotes(root: string, ref: string): string[] {
  let tip: string;
  let config: SlopGuardConfig;
  try {
    tip = revParseCommit(root, ref);
    config = loadConfig(root, tip);
  } catch {
    return [];
  }
  if (!config.verification.areas.length) return [];
  try {
    const plan = buildPlan(root, config, tip, resolveMergeBase(root, tip));
    const report = classify(plan, config, loadWorkingConfig(root).verification);
    return report ? classificationErrors(report) : [];
  } catch {
    return [UNKNOWN];
  }
}
