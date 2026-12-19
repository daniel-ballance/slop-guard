/**
 * Configuration and waiver loading for slop-guard-ts (including immutable base reads).
 */

import { parseVerification } from "./verification-policy.ts";
import { parseCopies } from "./checks/generated-copies.ts";
import { APPROVAL_FILE } from "./approval-record.ts";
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
  type AuthoritativeLockfile,
  type LayerRule,
  type SlopGuardConfig,
  type Waiver,
} from "./config-defaults.ts";
import {
  asBool,
  asPosInt,
  asRawStrArray,
  asStrArray,
  isValidIsoDate,
  parseAuthoritativeLockfile,
  parseLayerRules,
  parseWaivers,
} from "./config-parsers.ts";
import { gitShowOptionalAtCommit, listGitTreeFiles, revParseCommit } from "./git.ts";
import type { PolicyTree } from "./config-paths.ts";
import { isRecord } from "./syntax.ts";
import {
  detectReactInWorkspace,
  detectSourceRoots,
  detectTestRoots,
  detectWorkspaceMembers,
  findAncestorPolicyRoot,
  normalizeRelPath,
} from "./workspaces.ts";

export {
  detectReactInWorkspace,
  detectSourceRoots,
  detectTestRoots,
  detectWorkspaceMembers,
  findAncestorPolicyRoot,
  isValidIsoDate,
  normalizeRelPath,
  type AuthoritativeLockfile,
  type LayerRule,
  type SlopGuardConfig,
  type Waiver,
};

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

export function readOptionalFile(filePath: string): string | null {
  const stat = fs.lstatSync(filePath, { throwIfNoEntry: false });
  if (stat?.isSymbolicLink())
    throw new Error("Refusing symlinked policy or configuration input: " + filePath);
  return stat?.isFile() ? fs.readFileSync(filePath, "utf8") : null;
}

function extractTsSection(configText: string | null): Record<string, unknown> | null {
  if (configText === null) {
    return null;
  }
  const parsed = parseToml(configText);
  if (!isRecord(parsed) || !("ts" in parsed)) {
    if (isRecord(parsed) && "ts-verification" in parsed)
      throw new Error("Verification requires a static policy in the same file.");
    return null;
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
  if ("ts-verification" in parsed) {
    if ("verification" in tsVal) throw new Error("Duplicate verification policy.");
    return { ...tsVal, verification: parsed["ts-verification"] };
  }
  return tsVal;
}

function resolveRequiredVersion(ts: Record<string, unknown>): string | null {
  const raw = ts["required_version"];
  return typeof raw === "string" && raw.trim().length > 0 ? raw.trim() : null;
}

function buildNumericAndFlagConfig(ts: Record<string, unknown>) {
  return {
    verification: parseVerification(ts["verification"]),
    authoritativeLockfile: parseAuthoritativeLockfile(ts["authoritative_lockfile"]),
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

interface ResolvedDefaults {
  readonly sourceRoots: readonly string[];
  readonly testRoots: readonly string[];
  readonly allowedConfigs: readonly string[];
  readonly protectedPaths: readonly string[];
}

function buildPathAndRuleConfig(
  ts: Record<string, unknown>,
  defaults: ResolvedDefaults,
  tree?: PolicyTree,
) {
  return {
    ...buildToolConfig(ts, defaults, tree),
    hasExplicitSourceRoots: ts["source_roots"] !== undefined,
    hasExplicitTestRoots: ts["test_roots"] !== undefined,
    sourceRoots: asStrArray(ts["source_roots"], defaults.sourceRoots, "source_roots"),
    testRoots: asStrArray(ts["test_roots"], defaults.testRoots, "test_roots"),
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
      tree,
    ),
    generatedCopies: parseCopies(ts["generated_copies"]),
    allowedJsPaths: asStrArray(ts["allowed_js_paths"], [], "allowed_js_paths", tree),
    guardrailsTestExemptPaths: asStrArray(
      ts["guardrails_test_exempt_paths"],
      [],
      "guardrails_test_exempt_paths",
      tree,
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
    disabledRules: asRawStrArray(ts["disabled_rules"], [], "disabled_rules"),
  };
}

function buildToolConfig(
  ts: Record<string, unknown>,
  defaults: ResolvedDefaults,
  tree?: PolicyTree,
) {
  const baseAllowed = asStrArray(
    ts["allowed_tool_configs"],
    defaults.allowedConfigs,
    "allowed_tool_configs",
    tree,
  );
  const extraAllowed = asStrArray(
    ts["extra_allowed_tool_configs"],
    [],
    "extra_allowed_tool_configs",
    tree,
  );
  const baseProtected = asStrArray(
    ts["protected_paths"],
    defaults.protectedPaths,
    "protected_paths",
    tree,
  );
  const extraProtected = asStrArray(ts["extra_protected_paths"], [], "extra_protected_paths", tree);
  const protectedPaths = new Set([
    ...defaults.protectedPaths,
    ...baseProtected,
    ...baseAllowed,
    ...extraAllowed,
    ...extraProtected,
  ]);
  const protectRepoApproval = protectedPaths.delete(APPROVAL_FILE);
  return {
    explicitToolConfigs: [...(ts["allowed_tool_configs"] ? baseAllowed : []), ...extraAllowed],
    allowedToolConfigs: [...new Set([...baseAllowed, ...extraAllowed])],
    protectedPaths: [...protectedPaths],
    protectRepoApproval,
  };
}

interface WorkspaceOptions {
  readonly submodules?: ReadonlySet<string>;
  readonly inferenceFiles?: readonly string[];
  readonly workspaceLogLevel?: "error" | "warn";
}

function workspaceDefaults(
  repoRoot: string | null,
  members: readonly string[],
  treePaths: readonly string[] | null,
  { submodules, inferenceFiles }: WorkspaceOptions,
): ResolvedDefaults {
  const visibleMembers = inferenceFiles
    ? members.filter((dir) => inferenceFiles.some((file) => file.startsWith(dir + "/")))
    : members;
  const files = inferenceFiles ?? treePaths;
  const defaultSourceRoots =
    repoRoot !== null ? detectSourceRoots(repoRoot, visibleMembers, files, submodules) : ["src"];
  const defaultTestRoots =
    repoRoot !== null ? detectTestRoots(repoRoot, visibleMembers, files, submodules) : ["tests"];
  const memberConfigs = members.flatMap((m) => [`${m}/package.json`, `${m}/tsconfig.json`]);
  const memberLocks = members
    .map((member) => `${member}/package-lock.json`)
    .filter((file) =>
      treePaths !== null
        ? treePaths.includes(file)
        : repoRoot !== null && fs.existsSync(path.join(repoRoot, file)),
    );
  const memberProtected = members.flatMap((m) => [
    `${m}/package.json`,
    `${m}/tsconfig.json`,
    `${m}/package-lock.json`,
  ]);

  return {
    sourceRoots: defaultSourceRoots,
    testRoots: defaultTestRoots,
    allowedConfigs: [...DEFAULT_ALLOWED_TOOL_CONFIGS, ...memberConfigs, ...memberLocks],
    protectedPaths: [...DEFAULT_PROTECTED_PATHS, ...memberProtected],
  };
}

/**
 * Parse `slop-guard.toml` and optional `waivers.toml` into an immutable SlopGuardConfig.
 */
export function parseConfigText(
  configText: string | null,
  options: WorkspaceOptions & {
    readonly waiversText?: string | null;
    readonly repoRoot?: string | null;
    readonly workspaceYamlText?: string | null;
    readonly packageJsonText?: string | null;
    readonly policySha?: string | null;
    readonly policyTreePaths?: readonly string[] | null;
  } = {},
): SlopGuardConfig {
  const table = extractTsSection(configText);
  const tsSection = table ?? {};
  const repoRoot = options.repoRoot ?? null;
  const treePaths = options.policyTreePaths ?? null;
  const members =
    repoRoot !== null
      ? detectWorkspaceMembers(
          repoRoot,
          options.workspaceYamlText ?? null,
          options.packageJsonText ?? null,
          treePaths,
          options,
        )
      : [];
  return {
    ...buildPathAndRuleConfig(
      tsSection,
      workspaceDefaults(repoRoot, members, treePaths, options),
      repoRoot === null ? undefined : { root: repoRoot, files: treePaths },
    ),
    ...buildNumericAndFlagConfig(tsSection),
    requiredVersion: resolveRequiredVersion(tsSection),
    policySha: options.policySha ?? null,
    hasTsPolicy: table !== null,
    waivers: parseWaivers(options.waiversText),
  };
}

/**
 * Load policy from working tree or strictly from a verified `--base` git commit SHA.
 */
export function loadConfig(root: string, baseRef?: string | null): SlopGuardConfig {
  if (baseRef !== undefined && baseRef !== null) {
    const commitSha = revParseCommit(root, baseRef);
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
  return loadWorkingConfig(root);
}

export function loadWorkingConfig(root: string, options: WorkspaceOptions = {}) {
  return parseConfigText(readOptionalFile(path.join(root, "slop-guard.toml")), {
    ...options,
    waiversText: readOptionalFile(path.join(root, "waivers.toml")),
    repoRoot: root,
    workspaceYamlText: readOptionalFile(path.join(root, "pnpm-workspace.yaml")),
    packageJsonText: readOptionalFile(path.join(root, "package.json")),
    policySha: null,
  });
}
