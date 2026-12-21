/**
 * Semantic policy-weakening detection between a base git ref and the working tree.
 */

import fs from "node:fs";
import path from "node:path";
import { weakenedShimPaths } from "./checks/shim-metadata.ts";
import { GENERATED_TASK_RUNNER } from "./config-defaults.ts";
import { diskReader } from "./config-paths.ts";
import { loadConfig, type LayerRule, type SlopGuardConfig } from "./config.ts";
import { gitDiffChangedPaths, gitShowOptionalAtCommit, listGitTreeFiles } from "./git.ts";
import { isRecord } from "./syntax.ts";
import type { Verification } from "./verification-policy.ts";

const MANIFEST_PATH = "verification/manifest.json";

const CEILINGS = [
  ["max_file_loc", "maxFileLoc"],
  ["max_test_file_loc", "maxTestFileLoc"],
  ["max_function_loc", "maxFunctionLoc"],
  ["max_nesting_depth", "maxNestingDepth"],
  ["max_public_methods", "maxPublicMethods"],
  ["max_hooks_files", "maxHooksFiles"],
  ["clone_window_lines", "cloneWindowLines"],
  ["min_clone_line_length", "minCloneLineLength"],
] as const;

const EXPANDABLE = [
  ["disabled_rules", "disabledRules"],
  ["exclude_paths", "excludePaths"],
  ["guardrails_test_exempt_paths", "guardrailsTestExemptPaths"],
  ["allowed_tool_configs", "allowedToolConfigs"],
  ["allowed_ambient_paths", "allowedAmbientPaths"],
  ["allowed_js_paths", "allowedJsPaths"],
  ["allowed_magic_comments", "allowedMagicComments"],
  ["domain_allowed_imports", "domainAllowedImports"],
] as const;

const SHRINKABLE = [
  ["source_roots", "sourceRoots"],
  ["test_roots", "testRoots"],
  ["domain_paths", "domainPaths"],
  ["shim_paths", "shimPaths"],
  ["ui_paths", "uiPaths"],
  ["hooks_paths", "hooksPaths"],
  ["ui_forbidden_imports", "uiForbiddenImports"],
] as const;

const FLAGS = [
  ["react", "react"],
  ["react_compiler", "reactCompiler"],
  ["fail_on_unsupported_extensions", "failOnUnsupportedExtensions"],
] as const;

function addedItems(before: readonly string[], after: readonly string[]): string[] {
  const prev = new Set(before);
  return [...new Set(after.filter((item) => !prev.has(item)))].toSorted();
}

function removedItems(before: readonly string[], after: readonly string[]): string[] {
  const next = new Set(after);
  return [...new Set(before.filter((item) => !next.has(item)))].toSorted();
}

function diffLayerRules(before: readonly LayerRule[], after: readonly LayerRule[]): string[] {
  const afterByName = new Map(after.map((rule) => [rule.name, rule]));
  const weakenings: string[] = [];
  for (const rule of before) {
    const next = afterByName.get(rule.name);
    if (!next) {
      weakenings.push(`layer_rules removed: ${rule.name}`);
      continue;
    }
    const lostFrom = removedItems(rule.from, next.from);
    if (lostFrom.length)
      weakenings.push(`layer rule '${rule.name}' removed from: ${lostFrom.join(", ")}`);
    const lostForbid = removedItems(rule.forbid, next.forbid);
    if (lostForbid.length)
      weakenings.push(`layer rule '${rule.name}' removed forbid: ${lostForbid.join(", ")}`);
  }
  return weakenings;
}

function diffConfigFields(base: SlopGuardConfig, head: SlopGuardConfig): string[] {
  const weakenings: string[] = [];
  for (const [label, key] of CEILINGS) {
    if (head[key] > base[key])
      weakenings.push(`${label} raised ${String(base[key])} -> ${String(head[key])}`);
  }
  for (const [label, key] of EXPANDABLE) {
    const added = addedItems(base[key], head[key]);
    if (added.length) weakenings.push(`${label} expanded: ${added.join(", ")}`);
  }
  for (const [label, key] of SHRINKABLE) {
    const removed = removedItems(base[key], head[key]);
    if (removed.length) weakenings.push(`${label} removed: ${removed.join(", ")}`);
  }
  for (const [label, key] of FLAGS) {
    if (base[key] && !head[key]) weakenings.push(`${label} disabled`);
  }
  weakenings.push(...diffLayerRules(base.layerRules, head.layerRules));
  return weakenings;
}

function diffWaivers(base: SlopGuardConfig, head: SlopGuardConfig): string[] {
  const prev = new Map(base.waivers.map((w) => [`${w.rule}\0${w.path}`, w.expires]));
  const weakenings: string[] = [];
  for (const waiver of head.waivers) {
    const prior = prev.get(`${waiver.rule}\0${waiver.path}`);
    if (prior === undefined) {
      weakenings.push(`waiver added: ${waiver.rule} on ${waiver.path} (expires ${waiver.expires})`);
    } else if (waiver.expires > prior) {
      weakenings.push(
        `waiver extended: ${waiver.rule} on ${waiver.path} (${prior} -> ${waiver.expires})`,
      );
    }
  }
  return weakenings;
}

function diffArea(
  before: Verification["areas"][number],
  after: Verification["areas"][number],
): string[] {
  const weakenings: string[] = [];
  for (const key of ["paths", "tests", "checks", "gates", "needs"] as const) {
    const removed = removedItems(before[key], after[key]);
    if (removed.length)
      weakenings.push(`verification area '${before.id}' removed ${key}: ${removed.join(", ")}`);
  }
  const afterRegs = new Map(after.regressions);
  for (const [name, expected] of before.regressions) {
    if (afterRegs.get(name) !== expected)
      weakenings.push(`verification area '${before.id}' changed regression '${name}'`);
  }
  for (const [profile, checks] of Object.entries(before.profileChecks)) {
    const nextChecks = after.profileChecks[profile] ?? [];
    const removed = removedItems(checks, nextChecks);
    if (removed.length)
      weakenings.push(
        `verification area '${before.id}' removed '${profile}' checks: ${removed.join(", ")}`,
      );
  }
  return weakenings;
}

function diffVerification(base: Verification, head: Verification): string[] {
  const weakenings: string[] = [];
  if (head.minTests < base.minTests)
    weakenings.push(
      `verification.min_tests lowered ${String(base.minTests)} -> ${String(head.minTests)}`,
    );
  if (head.score < base.score)
    weakenings.push(
      `verification.mutation_score lowered ${String(base.score)} -> ${String(head.score)}`,
    );
  if (base.runner.length && JSON.stringify(head.runner) !== JSON.stringify(base.runner)) {
    if (!head.runner.length) {
      weakenings.push("verification.runner removed");
    } else if (JSON.stringify(head.runner) === JSON.stringify(GENERATED_TASK_RUNNER)) {
      weakenings.push(
        "verification.runner changed (target: verification/run-guard; review launcher and tasks)",
      );
    } else {
      weakenings.push("verification.runner changed");
    }
  }
  const headAreas = new Map(head.areas.map((a) => [a.id, a]));
  for (const area of base.areas) {
    const next = headAreas.get(area.id);
    if (!next) weakenings.push(`verification area '${area.id}' removed`);
    else weakenings.push(...diffArea(area, next));
  }
  return weakenings;
}

function parseManifestAreas(raw: string): Map<string, Record<string, unknown>> {
  const parsed: unknown = JSON.parse(raw);
  const result = new Map<string, Record<string, unknown>>();
  if (!isRecord(parsed) || !Array.isArray(parsed["areas"])) return result;
  for (const item of parsed["areas"]) {
    if (isRecord(item) && typeof item["name"] === "string") result.set(item["name"], item);
  }
  return result;
}

function diffManifestArea(
  name: string,
  before: Record<string, unknown>,
  after: Record<string, unknown>,
): string[] {
  const bConf = before["conformance"];
  const aConf = after["conformance"];
  if (!isRecord(bConf) || !isRecord(aConf)) return [];
  const weakenings: string[] = [];
  const bMin = bConf["min_sequences"];
  const aMin = aConf["min_sequences"];
  if (typeof bMin === "number" && typeof aMin === "number" && aMin < bMin)
    weakenings.push(
      `conformance area '${name}' lowered min_sequences ${String(bMin)} -> ${String(aMin)}`,
    );
  const bFix = bConf["negative_fixtures"];
  const aFix = aConf["negative_fixtures"];
  if (Array.isArray(bFix) && Array.isArray(aFix)) {
    const removed = removedItems(
      bFix.filter((item): item is string => typeof item === "string"),
      aFix.filter((item): item is string => typeof item === "string"),
    );
    if (removed.length)
      weakenings.push(
        `conformance area '${name}' removed negative_fixtures: ${removed.join(", ")}`,
      );
  }
  return weakenings;
}

function diffManifest(root: string, baseTip: string): string[] {
  const baseRaw = gitShowOptionalAtCommit(root, baseTip, MANIFEST_PATH);
  if (baseRaw === null) return [];
  const headFile = path.join(root, MANIFEST_PATH);
  const stat = fs.lstatSync(headFile, { throwIfNoEntry: false });
  if (!stat?.isFile()) return [`${MANIFEST_PATH} removed`];
  try {
    const baseAreas = parseManifestAreas(baseRaw);
    const headAreas = parseManifestAreas(fs.readFileSync(headFile, "utf8"));
    const weakenings: string[] = [];
    for (const [name, before] of [...baseAreas.entries()].toSorted(([a], [b]) =>
      a.localeCompare(b),
    )) {
      const after = headAreas.get(name);
      if (!after) weakenings.push(`conformance manifest removed area '${name}'`);
      else weakenings.push(...diffManifestArea(name, before, after));
    }
    return weakenings;
  } catch {
    return [`${MANIFEST_PATH} could not be compared`];
  }
}

const SHIM_SKIP_DIRS = new Set([".git", "node_modules"]);

function walkShimDir(
  root: string,
  rel: string,
  baseFiles: ReadonlySet<string>,
  out: Set<string>,
): void {
  const abs = path.join(root, rel);
  const stat = fs.lstatSync(abs, { throwIfNoEntry: false });
  if (!stat?.isDirectory() || stat.isSymbolicLink()) return;
  for (const entry of fs.readdirSync(abs, { withFileTypes: true })) {
    if (SHIM_SKIP_DIRS.has(entry.name) || entry.isSymbolicLink()) continue;
    const child = `${rel}/${entry.name}`;
    if (entry.isDirectory()) walkShimDir(root, child, baseFiles, out);
    else if (entry.isFile() && !baseFiles.has(child)) out.add(child);
  }
}

function diffShims(root: string, baseTip: string, base: SlopGuardConfig): string[] {
  if (!base.shimPaths.length) return [];
  const files = new Set(listGitTreeFiles(root, baseTip));
  const changed = new Set(gitDiffChangedPaths(root, baseTip).scoped);
  for (const shimRoot of base.shimPaths) walkShimDir(root, shimRoot, files, changed);
  const weakened = weakenedShimPaths(root, baseTip, base, [...changed].toSorted(), {
    files,
    read: diskReader(root),
  });
  return [...weakened]
    .toSorted()
    .map((file) => `shim retirement trigger weakened or removed: ${file}`);
}

/**
 * Return non-blocking descriptions of semantic guardrail weakenings relative to `baseTip`.
 */
export function detectPolicyWeakenings(
  root: string,
  baseTip: string,
  head: SlopGuardConfig,
): readonly string[] {
  let base: SlopGuardConfig;
  try {
    base = loadConfig(root, baseTip);
  } catch {
    return ["Could not parse base policy for weakening comparison."];
  }
  const weakenings: string[] = [];
  if (base.hasTsPolicy) {
    if (!head.hasTsPolicy) {
      weakenings.push("policy removed (slop-guard.toml)");
    } else {
      weakenings.push(
        ...diffConfigFields(base, head),
        ...diffWaivers(base, head),
        ...diffVerification(base.verification, head.verification),
      );
    }
  }
  weakenings.push(...diffManifest(root, baseTip), ...diffShims(root, baseTip, base));
  return weakenings;
}
