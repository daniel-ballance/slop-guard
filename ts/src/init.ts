/**
 * Idempotent repository initializer (`slop-guard-ts init --dry-run --github --react`).
 */

import fs from "node:fs";
import path from "node:path";
import { detectSourceRoots, detectWorkspaceMembers } from "./config.ts";
import { isRecord } from "./syntax.ts";

export interface InitAction {
  readonly relPath: string;
  readonly kind: "create" | "update";
}

export interface InitOptions {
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

function detectReactDependency(pkgJsonText: string | null): boolean {
  if (pkgJsonText === null) {
    return false;
  }
  try {
    const parsed: unknown = JSON.parse(pkgJsonText);
    if (!isRecord(parsed)) {
      return false;
    }
    const depGroups = ["dependencies", "devDependencies", "peerDependencies"];
    for (const group of depGroups) {
      const rec = parsed[group];
      if (isRecord(rec) && ("react" in rec || "react-dom" in rec)) {
        return true;
      }
    }
  } catch {
    return false;
  }
  return false;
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

function renderSlopGuardToml(root: string, enableReact: boolean): string {
  const wsYaml = readOptional(path.join(root, "pnpm-workspace.yaml"));
  const pkgJson = readOptional(path.join(root, "package.json"));
  const members = detectWorkspaceMembers(root, wsYaml, pkgJson);
  const sourceRoots = detectSourceRoots(root, members);
  const effectiveSourceRoots = sourceRoots.length > 0 ? sourceRoots : ["src"];
  const testRoots = detectExistingDir(root, ["tests", "test", "__tests__"]);
  const effectiveTests = testRoots.length > 0 ? testRoots : ["tests"];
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
        uses: daniel-ballance/slop-guard/ts@abc26aaa577d0a17653c937bc291f396dab2623f
        with:
          path: .
          base-ref: \${{ github.event.pull_request.base.sha || github.event.before }}
          policy-ref: \${{ github.event.pull_request.base.sha || github.sha }}
          protect-configs: "true"
`;
}

/**
 * Plan and optionally apply idempotent `slop-guard-ts init` file creations.
 */
export function applyInit(root: string, options: InitOptions = {}): readonly InitAction[] {
  const dryRun = options.dryRun ?? false;
  const includeGithub = options.includeGithub ?? false;
  const nodeVersion = options.nodeVersion ?? "26";
  const pkgJsonText = readOptional(path.join(root, "package.json"));
  const reactEnabled = options.enableReact ?? detectReactDependency(pkgJsonText);
  const actions: InitAction[] = [];

  const configPath = path.join(root, "slop-guard.toml");
  if (!fs.existsSync(configPath)) {
    actions.push({ relPath: "slop-guard.toml", kind: "create" });
    if (!dryRun) {
      fs.writeFileSync(configPath, renderSlopGuardToml(root, reactEnabled), "utf8");
    }
  }

  if (includeGithub) {
    const wfRel = ".github/workflows/slop-guard-ts.yml";
    const wfPath = path.join(root, wfRel);
    if (!fs.existsSync(wfPath)) {
      actions.push({ relPath: wfRel, kind: "create" });
      if (!dryRun) {
        fs.mkdirSync(path.dirname(wfPath), { recursive: true });
        fs.writeFileSync(wfPath, renderGithubWorkflow(nodeVersion), "utf8");
      }
    }
  }

  return actions;
}
