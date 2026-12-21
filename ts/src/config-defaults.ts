/**
 * Policy interfaces and default constants for slop-guard-ts.
 */

import type { Verification } from "./verification-policy.ts";
import type { GeneratedCopy } from "./checks/generated-copies.ts";

export interface Waiver {
  readonly rule: string;
  readonly path: string;
  readonly reason: string;
  readonly expires: string;
}

export interface LayerRule {
  readonly name: string;
  readonly from: readonly string[];
  readonly forbid: readonly string[];
}

export type AuthoritativeLockfile = "pnpm-lock.yaml" | "package-lock.json";

export interface SlopGuardConfig {
  readonly hasExplicitSourceRoots: boolean;
  readonly hasExplicitTestRoots: boolean;
  readonly sourceRoots: readonly string[];
  readonly testRoots: readonly string[];
  readonly domainPaths: readonly string[];
  readonly shimPaths: readonly string[];
  readonly bootstrapPaths: readonly string[];
  readonly uiPaths: readonly string[];
  readonly hooksPaths: readonly string[];
  readonly sanitizerPaths: readonly string[];
  readonly allowedAmbientPaths: readonly string[];
  readonly generatedCopies: readonly GeneratedCopy[];
  readonly allowedJsPaths: readonly string[];
  readonly guardrailsTestExemptPaths: readonly string[];
  readonly explicitToolConfigs: readonly string[];
  readonly allowedToolConfigs: readonly string[];
  readonly excludePaths: readonly string[];
  readonly domainAllowedImports: readonly string[];
  readonly uiForbiddenImports: readonly string[];
  readonly layerRules: readonly LayerRule[];
  readonly allowedMagicComments: readonly string[];
  readonly protectedPaths: readonly string[];
  readonly disabledRules: readonly string[];
  readonly verification: Verification;
  readonly authoritativeLockfile: AuthoritativeLockfile | null;
  readonly react: boolean;
  readonly reactCompiler: boolean;
  readonly failOnUnsupportedExtensions: boolean;
  readonly maxFileLoc: number;
  readonly maxTestFileLoc: number;
  readonly maxFunctionLoc: number;
  readonly maxNestingDepth: number;
  readonly maxPublicMethods: number;
  readonly maxHooksFiles: number;
  readonly cloneWindowLines: number;
  readonly minCloneLineLength: number;
  readonly requiredVersion: string | null;
  readonly policySha: string | null;
  readonly hasTsPolicy: boolean;
  readonly waivers: readonly Waiver[];
}

export const KNOWN_TS_CONFIG_KEYS: ReadonlySet<string> = new Set([
  "source_roots",
  "test_roots",
  "domain_paths",
  "shim_paths",
  "bootstrap_paths",
  "ui_paths",
  "hooks_paths",
  "sanitizer_paths",
  "allowed_ambient_paths",
  "allowed_js_paths",
  "generated_copies",
  "guardrails_test_exempt_paths",
  "allowed_tool_configs",
  "extra_allowed_tool_configs",
  "exclude_paths",
  "domain_allowed_imports",
  "ui_forbidden_imports",
  "layer_rules",
  "allowed_magic_comments",
  "protected_paths",
  "extra_protected_paths",
  "disabled_rules",
  "verification",
  "authoritative_lockfile",
  "react",
  "react_compiler",
  "fail_on_unsupported_extensions",
  "max_file_loc",
  "max_test_file_loc",
  "max_function_loc",
  "max_nesting_depth",
  "max_public_methods",
  "max_shim_files",
  "max_hooks_files",
  "clone_window_lines",
  "min_clone_line_length",
  "required_version",
]);

const SHARED_TOOL_CONFIG_FILES: readonly string[] = [
  ".editorconfig",
  "package.json",
  "pnpm-workspace.yaml",
  "slop-guard.toml",
  "waivers.toml",
  "tsconfig.json",
  "tsconfig.base.json",
  "tsconfig.server.json",
  "tsconfig.ui.json",
  "tsconfig.tests.json",
  ".oxlintrc.json",
  ".oxfmtrc.json",
  ".dependency-cruiser.cjs",
  "knip.json",
  "vitest.config.ts",
  "vite.config.ts",
  "stryker.config.mjs",
  "playwright.config.ts",
];

export const DEFAULT_ALLOWED_TOOL_CONFIGS: readonly string[] = [...SHARED_TOOL_CONFIG_FILES];

export const DEFAULT_PROTECTED_PATHS: readonly string[] = [
  "slop-guard.toml",
  "waivers.toml",
  "scripts/check.ts",
  "scripts/check.sh",
  ".github",
];

export const DEPENDENCY_SEGMENTS: ReadonlySet<string> = new Set([
  ".venv",
  "venv",
  "build",
  "coverage",
  "dist",
  "out",
  "artifacts",
  "reports",
  "target",
  ".hg",
  ".stryker-tmp",
  "node_modules",
]);

export const DEFAULT_EXCLUDE_PATHS: readonly string[] = [".git", "migrations"];

export const DEFAULT_DOMAIN_ALLOWED_IMPORTS: readonly string[] = ["zod"];

export const DEFAULT_UI_FORBIDDEN_IMPORTS: readonly string[] = [
  "node:",
  "src/db",
  "src/clients",
  "src/services",
  "src/telemetry",
  "src/bootstrap",
];

export const DEFAULT_MAGIC_COMMENTS: readonly string[] = [
  "@__PURE__",
  "@__NO_SIDE_EFFECTS__",
  "@vite-ignore",
];

export const REMOVED_RULES: ReadonlySet<string> = new Set(["shim-budget-exceeded"]);

export const GENERATED_TASK_RUNNER: readonly string[] = [
  "uv",
  "run",
  "--no-project",
  "--python",
  "3.12",
  "python",
  "-I",
  "verification/run-guard",
];
