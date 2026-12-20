import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { isUnderAny, type SlopGuardConfig } from "./config.ts";
import { getGitPrefix, gitDiffChangedPaths, GitTrustError, revParseCommit, runGit } from "./git.ts";
import { knownProfiles, profileRunner, type Verification } from "./verification-policy.ts";

const ASSET_EXTENSION = /\.(?:css|scss|less|tcss|html?|sql)$/i;

type Areas = Verification["areas"];
export function git(root: string, args: string[]) {
  const result = runGit(root, args);
  if (!result.ok) throw new GitTrustError(result.stderr);
  return result.stdout;
}

function matches(file: string, prefixes: string[]) {
  return prefixes.includes(".") || isUnderAny(file, prefixes);
}

function impact(areas: Areas, changed: readonly string[]) {
  const reasons = new Map(
    areas.map((a) => [a.id, changed.filter((p) => matches(p, [...a.paths, ...a.selects]))]),
  );
  const pending = areas.filter((a) => reasons.get(a.id)?.length);
  for (const a of pending) {
    for (const other of a.needs) {
      const reason = reasons.get(other);
      const dependent = areas.find((rule) => rule.id === other);
      if (!reason?.length && dependent) pending.push(dependent);
      reason?.push("required by " + a.id);
    }
  }
  return Object.fromEntries([...reasons].filter(([, paths]) => paths.length > 0));
}

function regular(file: string) {
  return fs.lstatSync(file, { throwIfNoEntry: false })?.isFile() && fs.realpathSync(file) === file;
}

function ranges(root: string, base: string, name: string, added: Set<string>): [number, number][] {
  const file = path.join(root, name);
  if (!regular(file)) return [];
  if (added.has(name)) {
    const text = fs.readFileSync(file, "utf8");
    return text ? [[1, text.replace(/\n$/, "").split("\n").length]] : [];
  }
  const diff = git(root, [
    "--literal-pathspecs",
    "diff",
    "--no-renames",
    "--no-ext-diff",
    "--no-textconv",
    "--no-color",
    "--text",
    "-U0",
    base,
    "--",
    name,
  ]);
  const result: [number, number][] = [];
  for (const match of diff.matchAll(/^@@ -[0-9,]+ \+(\d+)(?:,(\d+))? @@/gm)) {
    const start = Number(match[1]);
    const length = Number(match[2] ?? "1");
    if (length) result.push([start, start + length - 1]);
  }
  return result;
}

export function sha256(data: string | Buffer) {
  return createHash("sha256").update(data).digest("hex");
}

function snapshot(root: string, changed: readonly string[]) {
  const hash = createHash("sha256");
  for (const name of changed) {
    const file = path.join(root, name);
    const info = fs.lstatSync(file, { throwIfNoEntry: false });
    const content = info?.isSymbolicLink()
      ? fs.readlinkSync(file)
      : regular(file)
        ? fs.readFileSync(file)
        : "";
    hash.update(JSON.stringify([name, info?.mode ?? 0, sha256(content)]));
  }
  return hash.digest("hex");
}

function unique(values: string[]) {
  return [...new Set(values)].toSorted();
}

function resolveProfile(policy: Verification, profile: string | null) {
  if (profile === null) return null;
  const available = knownProfiles(policy);
  if (!available.includes(profile)) {
    const known = available.length ? available.join(", ") : "none";
    throw new Error(
      "Unknown verification profile '" + profile + "'. Configured profiles: " + known + ".",
    );
  }
  return profile;
}

function availableProfiles(areas: Areas): Record<string, string[]> {
  const grouped = new Map<string, Set<string>>();
  for (const item of areas) {
    for (const [name, checks] of Object.entries(item.profileChecks)) {
      const bucket = grouped.get(name) ?? new Set<string>();
      for (const check of checks) bucket.add(check);
      grouped.set(name, bucket);
    }
  }
  return Object.fromEntries(
    [...grouped.keys()].toSorted().map((name) => [name, [...(grouped.get(name) ?? [])].toSorted()]),
  );
}

function obligations(areas: Areas, code: boolean, lines: boolean, profile: string | null) {
  if (profile !== null) {
    const checks = unique(
      areas.flatMap((a) =>
        Object.hasOwn(a.profileChecks, profile) ? (a.profileChecks[profile] ?? []) : [],
      ),
    );
    return {
      tests: [] as string[],
      checks,
      regressions: [] as [string, string][],
      gates: [] as string[],
      reports: checks.length ? ["checks.xml"] : [],
    };
  }
  const regressions = [
    ...new Map(areas.flatMap((a) => a.regressions).map((pair) => [pair.join("\0"), pair])),
  ]
    .toSorted(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
    .map(([, pair]) => pair);
  const tests = unique([...areas.flatMap((a) => a.tests), ...regressions.map(([n]) => n)]);
  const checks = unique(areas.flatMap((a) => a.checks));
  const gates = unique(areas.flatMap((a) => a.gates));
  const reports: string[] = [];
  if (code || tests.length) reports.push("junit.xml");
  if (checks.length) reports.push("checks.xml");
  if (regressions.length) reports.push("regressions.json");
  if (lines) reports.push("coverage.info");
  if (gates.includes("mutation")) reports.push("stryker.json");
  if (gates.includes("conformance")) reports.push("conformance.json");
  return { tests, checks, regressions, gates, reports: reports.toSorted() };
}

export interface PlanOptions {
  readonly full?: boolean;
  readonly profile?: string | null;
}

function productionScope(
  root: string,
  config: SlopGuardConfig,
  base: string,
  selected: Areas,
  state: {
    readonly changed: readonly string[];
    readonly added: Set<string>;
    readonly profile: string | null;
  },
) {
  const code = state.changed.filter((p) => /\.(?:[cm]?[jt]sx?|svelte)$/.test(p));
  const production = code.filter(
    (p) =>
      isUnderAny(p, config.sourceRoots) &&
      !isUnderAny(p, config.testRoots) &&
      !/\.(?:test|spec|d)\.[cm]?[jt]sx?$/.test(p),
  );
  const assets = state.changed.filter(
    (p) =>
      isUnderAny(p, config.sourceRoots) &&
      !isUnderAny(p, config.testRoots) &&
      ASSET_EXTENSION.test(p),
  );
  const lines: Record<string, [number, number][]> = {};
  if (state.profile === null) {
    for (const name of production) {
      const spans = ranges(root, base, name, state.added);
      if (spans.length) lines[name] = spans;
    }
  }
  const unmapped = unique(
    [...production, ...assets].filter((p) => !selected.some((a) => matches(p, a.paths))),
  );
  return { hasCode: code.length > 0, lines, unmapped };
}

export function buildPlan(
  root: string,
  config: SlopGuardConfig,
  tip: string,
  base: string,
  options: PlanOptions = {},
) {
  const full = options.full ?? false;
  const policy = config.verification;
  const selectedProfile = resolveProfile(policy, options.profile ?? null);
  const { scoped: changed } = gitDiffChangedPaths(root, base);
  const added = new Set(
    git(root, ["ls-files", "--others", "--exclude-per-directory=.gitignore", "-z"]).split("\0"),
  );
  const areas = impact(policy.areas, changed);
  if (full)
    for (const a of policy.areas)
      if (!Object.hasOwn(areas, a.id))
        Object.defineProperty(areas, a.id, { value: ["full verification"], enumerable: true });
  const selected = policy.areas.filter((a) => Object.hasOwn(areas, a.id));
  const { hasCode, lines, unmapped } = productionScope(root, config, base, selected, {
    changed,
    added,
    profile: selectedProfile,
  });
  const runner = selectedProfile === null ? policy.runner : profileRunner(policy, selectedProfile);
  const scenarios = unique(selected.flatMap((a) => a.scenarios));
  const available = availableProfiles(selected);
  return {
    schema_version: 1,
    engine: "ts",
    inactive_areas: policy.areas.filter((a) => !Object.hasOwn(areas, a.id)).map((a) => a.id),
    full,
    ...(selectedProfile !== null ? { profile: selectedProfile } : {}),
    base_sha: base,
    policy_sha: tip,
    head_sha: revParseCommit(root, "HEAD"),
    diff_sha256: snapshot(root, changed),
    project: getGitPrefix(root),
    changed,
    areas,
    ...(scenarios.length ? { scenarios } : {}),
    ...(Object.keys(available).length ? { available_profiles: available } : {}),
    lines,
    unmapped,
    runner,
    min_tests: policy.minTests,
    mutation_score: policy.score,
    ...obligations(selected, full || hasCode, Object.keys(lines).length > 0, selectedProfile),
  };
}

export type Plan = ReturnType<typeof buildPlan>;
