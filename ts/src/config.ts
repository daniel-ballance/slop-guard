/**
 * Configuration and waiver loading for slop-guard-ts (including strict --policy-ref reads).
 */

import fs from "node:fs";
import path from "node:path";
import { parse as parseToml } from "smol-toml";
import {
  DEFAULT_ALLOWED_TOOL_CONFIGS,
  DEFAULT_DOMAIN_ALLOWED_IMPORTS,
  DEFAULT_EXCLUDE_PATHS,
  DEFAULT_MAGIC_COMMENTS,
  DEFAULT_PROTECTED_PATHS,
  DEFAULT_UI_FORBIDDEN_IMPORTS,
  KNOWN_TS_CONFIG_KEYS,
  type LayerRule,
  type SlopGuardConfig,
  type Waiver,
} from "./config-defaults.ts";
import { gitShowOptionalAtCommit, listGitTreeFiles, revParseCommit } from "./git.ts";
import { isRecord } from "./syntax.ts";
import { detectSourceRoots, detectWorkspaceMembers, normalizeRelPath } from "./workspaces.ts";

export {
  detectSourceRoots,
  detectWorkspaceMembers,
  normalizeRelPath,
  type LayerRule,
  type SlopGuardConfig,
  type Waiver,
};

/**
 * Check whether an ISO YYYY-MM-DD string represents a real calendar date.
 */
export function isValidIsoDate(raw: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(raw)) {
    return false;
  }
  const [yStr, mStr, dStr] = raw.split("-");
  const year = Number.parseInt(yStr ?? "", 10);
  const month = Number.parseInt(mStr ?? "", 10);
  const day = Number.parseInt(dStr ?? "", 10);
  if (month < 1 || month > 12 || day < 1 || day > 31) {
    return false;
  }
  const probe = new Date(Date.UTC(year, month - 1, day));
  return (
    probe.getUTCFullYear() === year &&
    probe.getUTCMonth() === month - 1 &&
    probe.getUTCDate() === day
  );
}

/**
 * Check whether a normalized relative path matches or sits inside any prefix.
 */
export function isUnderAny(relPath: string, prefixes: readonly string[]): boolean {
  const norm = normalizeRelPath(relPath);
  for (const prefix of prefixes) {
    const clean = normalizeRelPath(prefix);
    if (clean.length > 0 && (norm === clean || norm.startsWith(`${clean}/`))) {
      return true;
    }
  }
  return false;
}

function asStrArray(raw: unknown, fallback: readonly string[], field: string): readonly string[] {
  if (raw === undefined || raw === null) {
    return fallback;
  }
  if (!Array.isArray(raw) || !raw.every((item) => typeof item === "string")) {
    throw new Error(`[ts].${field} must be an array of strings`);
  }
  return raw.map((item) => normalizeRelPath(item)).filter((item) => item.length > 0);
}

function asRawStrArray(
  raw: unknown,
  fallback: readonly string[],
  field: string,
): readonly string[] {
  if (raw === undefined || raw === null) {
    return fallback;
  }
  if (!Array.isArray(raw) || !raw.every((item) => typeof item === "string")) {
    throw new Error(`[ts].${field} must be an array of strings`);
  }
  return raw.map((item) => item.trim()).filter((item) => item.length > 0);
}

function asPosInt(raw: unknown, fallback: number, field: string): number {
  if (raw === undefined || raw === null) {
    return fallback;
  }
  if (typeof raw !== "number" || !Number.isInteger(raw) || raw < 1) {
    throw new Error(`[ts].${field} must be a positive integer`);
  }
  return raw;
}

function asBool(raw: unknown, fallback: boolean, field: string): boolean {
  if (raw === undefined || raw === null) {
    return fallback;
  }
  if (typeof raw !== "boolean") {
    throw new Error(`[ts].${field} must be a boolean`);
  }
  return raw;
}

function parseLayerRules(raw: unknown): readonly LayerRule[] {
  if (raw === undefined || raw === null) {
    return [];
  }
  if (!Array.isArray(raw)) {
    throw new Error("[ts].layer_rules must be an array of tables");
  }
  return raw.map((item) => {
    if (!isRecord(item)) {
      throw new Error("Each layer_rules entry must be a TOML table");
    }
    const name = typeof item["name"] === "string" ? item["name"].trim() : "";
    const from = asStrArray(item["from"], [], "layer_rules.from");
    const forbid = asRawStrArray(item["forbid"], [], "layer_rules.forbid");
    if (name.length === 0 || from.length === 0 || forbid.length === 0) {
      throw new Error("Each layer_rules entry requires non-empty name, from, and forbid");
    }
    return { name, from, forbid };
  });
}

function parseSingleWaiver(entry: unknown): Waiver {
  if (!isRecord(entry)) {
    throw new Error("Each [[waiver]] entry must be a TOML table");
  }
  const rule = typeof entry["rule"] === "string" ? entry["rule"].trim() : "";
  const relPath = typeof entry["path"] === "string" ? normalizeRelPath(entry["path"]) : "";
  const reason = typeof entry["reason"] === "string" ? entry["reason"].trim() : "";
  const rawExpires = entry["expires"];
  const expires =
    rawExpires instanceof Date
      ? rawExpires.toISOString().slice(0, 10)
      : typeof rawExpires === "string"
        ? rawExpires.trim()
        : "";
  if (!rule || !relPath || !reason || !isValidIsoDate(expires)) {
    throw new Error(
      `Waiver entry missing valid rule/path/reason/expires: ${JSON.stringify(entry)}`,
    );
  }
  return { rule, path: relPath, reason, expires };
}

function parseWaivers(rawToml: string | null | undefined): readonly Waiver[] {
  if (rawToml === null || rawToml === undefined) {
    return [];
  }
  const parsed = parseToml(rawToml);
  const rawList = isRecord(parsed) ? parsed["waiver"] : undefined;
  if (rawList === undefined) {
    return [];
  }
  if (!Array.isArray(rawList)) {
    throw new Error("waivers.toml `waiver` must be an array of tables ([[waiver]])");
  }
  return rawList.map((entry) => parseSingleWaiver(entry));
}

function readOptionalFile(filePath: string): string | null {
  return fs.existsSync(filePath) && fs.statSync(filePath).isFile()
    ? fs.readFileSync(filePath, "utf8")
    : null;
}

function extractTsSection(configText: string | null): Record<string, unknown> {
  if (configText === null) {
    return {};
  }
  const parsed = parseToml(configText);
  if (!isRecord(parsed) || !("ts" in parsed)) {
    return {};
  }
  const tsVal = parsed["ts"];
  if (!isRecord(tsVal)) {
    throw new Error("slop-guard.toml `[ts]` must be a TOML table.");
  }
  for (const key of Object.keys(tsVal)) {
    if (!KNOWN_TS_CONFIG_KEYS.has(key)) {
      throw new Error(`Unknown configuration key '[ts].${key}' in slop-guard.toml.`);
    }
  }
  return tsVal;
}

function resolveRequiredVersion(ts: Record<string, unknown>): string | null {
  const raw = ts["required_version"];
  return typeof raw === "string" && raw.trim().length > 0 ? raw.trim() : null;
}

function buildNumericAndFlagConfig(ts: Record<string, unknown>) {
  return {
    react: asBool(ts["react"], false, "react"),
    reactCompiler: asBool(ts["react_compiler"], false, "react_compiler"),
    failOnUnsupportedExtensions: asBool(
      ts["fail_on_unsupported_extensions"],
      false,
      "fail_on_unsupported_extensions",
    ),
    maxFileLoc: asPosInt(ts["max_file_loc"], 350, "max_file_loc"),
    maxTestFileLoc: asPosInt(ts["max_test_file_loc"], 600, "max_test_file_loc"),
    maxFunctionLoc: asPosInt(ts["max_function_loc"], 60, "max_function_loc"),
    maxNestingDepth: asPosInt(ts["max_nesting_depth"], 4, "max_nesting_depth"),
    maxPublicMethods: asPosInt(ts["max_public_methods"], 12, "max_public_methods"),
    maxShimFiles: asPosInt(ts["max_shim_files"], 3, "max_shim_files"),
    maxHooksFiles: asPosInt(ts["max_hooks_files"], 5, "max_hooks_files"),
    cloneWindowLines: asPosInt(ts["clone_window_lines"], 10, "clone_window_lines"),
    minCloneLineLength: asPosInt(ts["min_clone_line_length"], 12, "min_clone_line_length"),
  };
}

function buildPathAndRuleConfig(
  ts: Record<string, unknown>,
  defaultSourceRoots: readonly string[],
  defaultAllowedConfigs: readonly string[],
) {
  return {
    sourceRoots: asStrArray(ts["source_roots"], defaultSourceRoots, "source_roots"),
    testRoots: asStrArray(ts["test_roots"], ["tests"], "test_roots"),
    domainPaths: asStrArray(ts["domain_paths"], [], "domain_paths"),
    shimPaths: asStrArray(ts["shim_paths"], [], "shim_paths"),
    bootstrapPaths: asStrArray(ts["bootstrap_paths"], [], "bootstrap_paths"),
    uiPaths: asStrArray(ts["ui_paths"], [], "ui_paths"),
    hooksPaths: asStrArray(ts["hooks_paths"], [], "hooks_paths"),
    sanitizerPaths: asStrArray(ts["sanitizer_paths"], [], "sanitizer_paths"),
    allowedAmbientPaths: asStrArray(
      ts["allowed_ambient_paths"],
      ["src/vite-env.d.ts"],
      "allowed_ambient_paths",
    ),
    guardrailsTestExemptPaths: asStrArray(
      ts["guardrails_test_exempt_paths"],
      [],
      "guardrails_test_exempt_paths",
    ),
    allowedToolConfigs: asStrArray(
      ts["allowed_tool_configs"],
      defaultAllowedConfigs,
      "allowed_tool_configs",
    ),
    excludePaths: asStrArray(ts["exclude_paths"], DEFAULT_EXCLUDE_PATHS, "exclude_paths"),
    domainAllowedImports: asRawStrArray(
      ts["domain_allowed_imports"],
      DEFAULT_DOMAIN_ALLOWED_IMPORTS,
      "domain_allowed_imports",
    ),
    uiForbiddenImports: asRawStrArray(
      ts["ui_forbidden_imports"],
      DEFAULT_UI_FORBIDDEN_IMPORTS,
      "ui_forbidden_imports",
    ),
    layerRules: parseLayerRules(ts["layer_rules"]),
    allowedMagicComments: asRawStrArray(
      ts["allowed_magic_comments"],
      DEFAULT_MAGIC_COMMENTS,
      "allowed_magic_comments",
    ),
    protectedPaths: asStrArray(ts["protected_paths"], DEFAULT_PROTECTED_PATHS, "protected_paths"),
    disabledRules: asRawStrArray(ts["disabled_rules"], [], "disabled_rules"),
  };
}

/**
 * Parse `slop-guard.toml` and optional `waivers.toml` into an immutable SlopGuardConfig.
 */
export function parseConfigText(
  configText: string | null,
  options: {
    readonly waiversText?: string | null;
    readonly repoRoot?: string | null;
    readonly workspaceYamlText?: string | null;
    readonly packageJsonText?: string | null;
    readonly policySha?: string | null;
    readonly policyTreePaths?: readonly string[] | null;
  } = {},
): SlopGuardConfig {
  const tsSection = extractTsSection(configText);
  const repoRoot = options.repoRoot ?? null;
  const treePaths = options.policyTreePaths ?? null;
  const members =
    repoRoot !== null
      ? detectWorkspaceMembers(
          repoRoot,
          options.workspaceYamlText ?? null,
          options.packageJsonText ?? null,
          treePaths,
        )
      : [];
  const defaultSourceRoots =
    repoRoot !== null ? detectSourceRoots(repoRoot, members, treePaths) : ["src"];
  const memberConfigs = members.flatMap((m) => [`${m}/package.json`, `${m}/tsconfig.json`]);

  return {
    ...buildPathAndRuleConfig(tsSection, defaultSourceRoots, [
      ...DEFAULT_ALLOWED_TOOL_CONFIGS,
      ...memberConfigs,
    ]),
    ...buildNumericAndFlagConfig(tsSection),
    requiredVersion: resolveRequiredVersion(tsSection),
    policySha: options.policySha ?? null,
    waivers: parseWaivers(options.waiversText),
  };
}

/**
 * Load policy from working tree or strictly from a verified `--policy-ref` git commit SHA.
 */
export function loadConfig(root: string, policyRef?: string | null): SlopGuardConfig {
  if (policyRef !== undefined && policyRef !== null) {
    const commitSha = revParseCommit(root, policyRef);
    const treePaths = listGitTreeFiles(root, commitSha);
    return parseConfigText(gitShowOptionalAtCommit(root, commitSha, "slop-guard.toml"), {
      waiversText: gitShowOptionalAtCommit(root, commitSha, "waivers.toml"),
      repoRoot: root,
      workspaceYamlText: gitShowOptionalAtCommit(root, commitSha, "pnpm-workspace.yaml"),
      packageJsonText: gitShowOptionalAtCommit(root, commitSha, "package.json"),
      policySha: commitSha,
      policyTreePaths: treePaths,
    });
  }
  return parseConfigText(readOptionalFile(path.join(root, "slop-guard.toml")), {
    waiversText: readOptionalFile(path.join(root, "waivers.toml")),
    repoRoot: root,
    workspaceYamlText: readOptionalFile(path.join(root, "pnpm-workspace.yaml")),
    packageJsonText: readOptionalFile(path.join(root, "package.json")),
    policySha: null,
  });
}
