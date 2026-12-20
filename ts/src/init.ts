/**
 * Idempotent repository initializer (`slop-guard-ts init --dry-run --github --react`).
 */

import { replaceFile } from "./replace-file.ts";
import fs from "node:fs";
import path from "node:path";
import { parse as parseToml } from "smol-toml";
import {
  detectReactInWorkspace,
  detectSourceRoots,
  detectTestRoots,
  detectWorkspaceMembers,
} from "./config.ts";
import { initialInventory } from "./init-inventory.ts";
import { DEFAULT_EXCLUDE_PATHS } from "./config-defaults.ts";

export interface InitAction {
  readonly relPath: string;

  readonly kind: "create" | "update";
}

interface Preview extends InitAction {
  readonly content: string;
}

export function applyInit(root: string, options: InitOptions = {}): readonly InitAction[] {
  return initialize(root, options).map(({ relPath, kind }) => ({ relPath, kind }));
}

export interface InitOptions {
  readonly profile?: string;
  readonly dryRun?: boolean;
  readonly includeGithub?: boolean;
  readonly enableReact?: boolean;
  readonly nodeVersion?: string;
}

function readOptional(filePath: string): string | null {
  return fs.existsSync(filePath) && fs.statSync(filePath).isFile()
    ? fs.readFileSync(filePath, "utf8")
    : null;
}

function detectExistingDir(root: string, candidates: readonly string[]): readonly string[] {
  for (const rel of candidates) {
    const abs = path.join(root, rel);
    if (fs.existsSync(abs) && fs.statSync(abs).isDirectory()) {
      return [rel];
    }
  }
  return [];
}

function formatTomlList(items: readonly string[]): string {
  if (items.length === 0) {
    return "[]";
  }
  return `[${items.map((item) => JSON.stringify(item)).join(", ")}]`;
}

function fallbackRoots(root: string) {
  const scripts = fs
    .readdirSync(root)
    .filter((p) => /\.(?:[cm]?[jt]sx?|svelte)$/.test(p) && !/\.(?:config|test|spec|d)\./.test(p));
  return scripts.length ? scripts.toSorted() : ["src"];
}

function renderSlopGuardToml(
  root: string,
  members: readonly string[],
  enableReact: boolean,
  profile: string,
): string {
  const { sources, configs, declarations } = initialInventory(root);
  const sourceRoots = [...detectSourceRoots(root, members), ...sources];
  const effectiveSourceRoots = sourceRoots.length > 0 ? sourceRoots : fallbackRoots(root);
  const effectiveTests = detectTestRoots(root, members);
  const hasDualLockfiles =
    fs.existsSync(path.join(root, "pnpm-lock.yaml")) &&
    fs.existsSync(path.join(root, "package-lock.json"));
  const domainPaths = detectExistingDir(root, ["src/domain"]);
  const shimPaths = detectExistingDir(root, ["src/_shims"]);
  const bootstrapPaths = detectExistingDir(root, ["src/bootstrap"]);
  const uiPaths = enableReact
    ? detectExistingDir(root, ["src/interfaces/ui", "src/renderer", "src/components", "src/ui"])
    : [];
  const hooksPaths = enableReact
    ? detectExistingDir(root, ["src/interfaces/ui/hooks", "src/renderer/hooks", "src/hooks"])
    : [];

  const lines = [
    "[[ts-verification.areas]]",
    'id = "baseline"',
    `paths = ${formatTomlList([...effectiveSourceRoots, ...effectiveTests])}`,
    "",
    "[ts]",
    `source_roots = ${formatTomlList(effectiveSourceRoots)}`,
    `test_roots = ${formatTomlList(effectiveTests)}`,
    `react = ${String(enableReact)}`,
    "max_file_loc = 350",
    "max_test_file_loc = 600",
    "max_function_loc = 60",
    "max_nesting_depth = 4",
    "max_public_methods = 12",
  ];
  addConventions(lines, profile);
  addInventory(lines, configs, declarations);
  if (hasDualLockfiles) {
    lines.push('authoritative_lockfile = "pnpm-lock.yaml"');
  }
  if (domainPaths.length > 0) {
    lines.push(`domain_paths = ${formatTomlList(domainPaths)}`);
  }
  if (shimPaths.length > 0) {
    lines.push(`shim_paths = ${formatTomlList(shimPaths)}`);
  }
  if (bootstrapPaths.length > 0) {
    lines.push(`bootstrap_paths = ${formatTomlList(bootstrapPaths)}`);
  }
  if (uiPaths.length > 0) {
    lines.push(`ui_paths = ${formatTomlList(uiPaths)}`);
  }
  if (hooksPaths.length > 0) {
    lines.push(`hooks_paths = ${formatTomlList(hooksPaths)}`);
  }
  return `${lines.join("\n")}\n`;
}

function renderGithubWorkflow(nodeVersion: string): string {
  return `name: slop-guard-ts

on:
  pull_request:
  push:
    branches: [main]

permissions:
  contents: read

jobs:
  trusted-static:
    name: Trusted static guardrails
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
        with:
          fetch-depth: 0
      - uses: pnpm/action-setup@73e46992e05b19abd31f2f3c20e0e7370d762115
        with:
          version: "12.29.0"
      - uses: actions/setup-node@8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce
        with:
          node-version: "${nodeVersion}"
      - name: Run isolated slop-guard-ts against immutable base policy
        uses: daniel-ballance/slop-guard/ts@4a0660983b4987a537a64f4a4d12160fcb648abf
        with:
          path: .
          base-ref: \${{ github.event.pull_request.base.sha || (!github.event.created && github.event.before) || '' }}
          protect-configs: \${{ github.event_name == 'pull_request' && 'true' || 'false' }}
`;
}

function checkDestination(root: string, relative: string): void {
  let current = root;
  for (const part of ["", ...relative.split("/")]) {
    current = path.join(current, part);
    const stat = fs.lstatSync(current, { throwIfNoEntry: false });
    if (stat?.isSymbolicLink())
      throw new Error(`Refusing to initialize through symlink '${current}'.`);
    if (stat && current === path.join(root, relative) && !stat.isFile()) {
      throw new Error(`Expected a regular file at '${current}'.`);
    }
  }
}

function planConfigAction(
  root: string,
  members: readonly string[],
  reactEnabled: boolean,
  options: InitOptions,
): Preview | null {
  const configPath = path.join(root, "slop-guard.toml");
  const existing = readOptional(configPath);
  if (existing !== null && "ts" in parseToml(existing)) return null;
  const section = renderSlopGuardToml(root, members, reactEnabled, options.profile ?? "strict");
  const separator =
    existing === null || existing.endsWith("\n\n") ? "" : existing.endsWith("\n") ? "\n" : "\n\n";
  const content = separator + section;
  if (!options.dryRun) {
    if (existing === null) fs.writeFileSync(configPath, content, { flag: "wx" });
    else replaceFile(configPath, existing + content);
  }
  return { relPath: "slop-guard.toml", kind: existing === null ? "create" : "update", content };
}

/**
 * Plan and optionally apply idempotent `slop-guard-ts init` file creations or polyglot `[ts]` appends.
 */
export function initialize(root: string, options: InitOptions = {}): readonly Preview[] {
  if (fs.realpathSync(root) !== path.resolve(root))
    throw new Error(`Refusing to initialize through a symlink in '${root}'.`);
  validateOptions(options);
  const dryRun = options.dryRun ?? false;
  const includeGithub = options.includeGithub ?? false;
  const wfRel = ".github/workflows/slop-guard-ts.yml";
  checkDestination(root, "slop-guard.toml");
  if (includeGithub) checkDestination(root, wfRel);
  const nodeVersion = options.nodeVersion ?? "26";
  const wsYaml = readOptional(path.join(root, "pnpm-workspace.yaml"));
  const pkgJson = readOptional(path.join(root, "package.json"));
  const members = detectWorkspaceMembers(root, wsYaml, pkgJson);
  const reactEnabled = options.enableReact ?? detectReactInWorkspace(root, members);
  const actions: Preview[] = [];

  const configAction = planConfigAction(root, members, reactEnabled, options);
  if (configAction !== null) {
    actions.push(configAction);
  }

  if (includeGithub) {
    const wfPath = path.join(root, wfRel);
    if (!fs.existsSync(wfPath)) {
      const content = renderGithubWorkflow(nodeVersion);
      actions.push({ relPath: wfRel, kind: "create", content });
      if (!dryRun) {
        fs.mkdirSync(path.dirname(wfPath), { recursive: true });
        checkDestination(root, wfRel);
        fs.writeFileSync(wfPath, content, { flag: "wx" });
      }
    }
  }

  return actions;
}

function addInventory(lines: string[], configs: string[], declarations: string[]) {
  if (configs.length) lines.push(`extra_allowed_tool_configs = ${formatTomlList(configs)}`);
  if (declarations.length) {
    lines.push(`exclude_paths = ${formatTomlList([...DEFAULT_EXCLUDE_PATHS, ...declarations])}`);
    lines.push(`extra_protected_paths = ${formatTomlList(declarations)}`);
  }
}

function addConventions(lines: string[], profile: string) {
  if (profile === "integrity")
    lines.push(
      "disabled_rules = " +
        formatTomlList([
          "no-comments",
          "no-jsx-inline-comment",
          "no-junk-drawer-module",
          "max-file-loc",
          "max-test-file-loc",
          "max-function-loc",
          "max-class-methods",
          "max-nesting-depth",
        ]),
    );
}

function validateOptions(options: InitOptions) {
  if (options.profile && !["strict", "integrity"].includes(options.profile))
    throw new Error("Choose --profile strict or integrity.");
}

export function adoptionNotes(root: string, actions: readonly Preview[]) {
  const warnings = actions.length
    ? [
        "Have an owner review all proposed inputs. The protected check uses base policy until approval.",
      ]
    : [];
  if (actions.some((a) => a.relPath.endsWith(".yml")))
    warnings.push(
      "Generated CI runs static checks only. Configure project execution and evidence separately.",
    );
  if (actions.some((a) => a.content.includes('id = "baseline"')))
    warnings.push(
      "A baseline verification area keeps new directories classified. Add a verification runner before using plan or verify.",
    );
  if (
    actions.some((a) => a.content.includes('source_roots = ["src"]')) &&
    !fs.existsSync(path.join(root, "src"))
  )
    warnings.push("No sources found. Create src/ or specify source_roots before checking.");
  return warnings;
}
