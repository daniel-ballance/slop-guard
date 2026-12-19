import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { isUnderAny, type SlopGuardConfig } from "./config.ts";
import { getGitPrefix, gitDiffChangedPaths, GitTrustError, revParseCommit, runGit } from "./git.ts";
import type { Verification } from "./verification-policy.ts";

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
  const reasons = new Map(areas.map((a) => [a.id, changed.filter((p) => matches(p, a.paths))]));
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

function obligations(areas: Areas, code: boolean, lines: boolean) {
  const regressions = areas.flatMap((a) => a.regressions);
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

export function buildPlan(
  root: string,
  config: SlopGuardConfig,
  tip: string,
  base: string,
  full = false,
) {
  const { scoped: changed } = gitDiffChangedPaths(root, base);
  const added = new Set(
    git(root, ["ls-files", "--others", "--exclude-per-directory=.gitignore", "-z"]).split("\0"),
  );
  const policy = config.verification;
  const areas = impact(policy.areas, changed);
  if (full)
    for (const a of policy.areas)
      if (!Object.hasOwn(areas, a.id))
        Object.defineProperty(areas, a.id, { value: ["full verification"], enumerable: true });
  const selected = policy.areas.filter((a) => Object.hasOwn(areas, a.id));
  const code = changed.filter((p) => /\.(?:[cm]?[jt]sx?|svelte)$/.test(p));
  const production = code.filter(
    (p) =>
      isUnderAny(p, config.sourceRoots) &&
      !isUnderAny(p, config.testRoots) &&
      !/\.(?:test|spec|d)\.[cm]?[jt]sx?$/.test(p),
  );
  const lines: Record<string, [number, number][]> = {};
  for (const name of production) {
    const spans = ranges(root, base, name, added);
    if (spans.length) lines[name] = spans;
  }
  const unmapped = production.filter((p) => !selected.some((a) => matches(p, a.paths)));
  return {
    schema_version: 1,
    engine: "ts",
    inactive_areas: policy.areas.filter((a) => !Object.hasOwn(areas, a.id)).map((a) => a.id),
    full,
    base_sha: base,
    policy_sha: tip,
    head_sha: revParseCommit(root, "HEAD"),
    diff_sha256: snapshot(root, changed),
    project: getGitPrefix(root),
    changed,
    areas,
    lines,
    unmapped,
    runner: policy.runner,
    min_tests: policy.minTests,
    mutation_score: policy.score,
    ...obligations(selected, full || code.length > 0, Object.keys(lines).length > 0),
  };
}

export type Plan = ReturnType<typeof buildPlan>;
