/**
 * Shadow tool config, embedded-git, tracked-gitignored file, and protected rubric diff checks.
 */

import { protectExtends } from "./config-extends.ts";
import { weakenedShimPaths } from "./shim-metadata.ts";
import fs from "node:fs";
import path from "node:path";
import { diskExclusions } from "../files-visibility.ts";
import { isUnderAny, normalizeRelPath, type SlopGuardConfig } from "../config.ts";
import { createFinding, type Finding } from "../findings.ts";
import { isRecord } from "../syntax.ts";
import {
  gitShowOptionalAtCommit,
  gitDiffChangedPaths,
  listGitTreeFiles,
  listTrackedGitignoredFiles,
} from "../git.ts";

const SHADOW_CONFIG_PATTERNS: readonly RegExp[] = [
  /^tsconfig.*\.json$/i,
  /^\.oxlintrc(?:\..+)?$/i,
  /^oxlint\.config\.(?:ts|mts|cts|js|mjs|cjs)$/i,
  /^oxlint\.json$/i,
  /^\.oxfmtrc(?:\..+)?$/i,
  /^eslint\.config\.(?:ts|mts|cts|js|mjs|cjs)$/i,
  /^\.eslintrc(?:\..+)?$/i,
  /^\.eslintignore$/i,
  /^\.prettierignore$/i,
  /^\.prettierrc(?:\..+)?$/i,
  /^prettier\.config\.(?:ts|mts|cts|js|mjs|cjs)$/i,
  /^biome\.jsonc?$/i,
  /^vitest\.(?:config|workspace)\.(?:ts|mts|cts|js|mjs|cjs|json)$/i,
  /^vite\.config\.(?:ts|mts|cts|js|mjs|cjs)$/i,
  /^stryker\.(?:config|conf)\.(?:ts|mts|cts|js|mjs|cjs|json)$/i,
  /^jest\.config\.(?:ts|mts|cts|js|mjs|cjs|json)$/i,
  /^\.c8rc(?:\..+)?$/i,
  /^\.nycrc(?:\..+)?$/i,
  /^knip\.(?:json|jsonc|ts|mts|cts|js|mjs|cjs)$/i,
  /^playwright\.config\.(?:ts|mts|cts|js|mjs|cjs)$/i,
  /^babel\.config\.(?:ts|mts|cts|js|mjs|cjs|json)$/i,
  /^\.babelrc(?:\..+)?$/i,
  /^\.?dependency-cruiser\.(?:js|cjs|mjs|json)$/i,
  /^\.npmrc$/i,
  /^\.pnpmfile\.cjs$/i,
  /^\.editorconfig$/i,
  /^slop-guard\.toml$/i,
  /^waivers\.toml$/i,
  /^package\.json$/i,
];

function isShadowConfigName(fileName: string, rel: string): boolean {
  if (
    rel.includes("/") &&
    /^(?:pnpm-(?:workspace|lock)\.yaml|package-lock\.json|npm-shrinkwrap\.json|yarn\.lock|bun\.lockb?)$/i.test(
      fileName,
    )
  )
    return true;
  return SHADOW_CONFIG_PATTERNS.some((pattern) => pattern.test(fileName));
}

function isEmbeddedGitDir(absDir: string): boolean {
  const headPath = path.join(absDir, "HEAD");
  const configPath = path.join(absDir, "config");
  const objectsPath = path.join(absDir, "objects");
  const refsPath = path.join(absDir, "refs");
  try {
    return (
      fs.lstatSync(headPath).isFile() &&
      fs.lstatSync(configPath).isFile() &&
      fs.lstatSync(objectsPath).isDirectory() &&
      fs.lstatSync(refsPath).isDirectory()
    );
  } catch {
    return false;
  }
}

function pushShadowFinding(findings: Finding[], childRel: string): void {
  findings.push(
    createFinding({
      rule: "no-shadow-tool-config",
      path: childRel,
      line: 1,
      blocking: true,
      message: `Unallowlisted tool config '${childRel}'. Consolidate into allowlisted root configs or add the exact path to [ts].extra_allowed_tool_configs.`,
    }),
  );
}

interface ConfigWalkContext {
  readonly root: string;
  readonly config: SlopGuardConfig;
  readonly excluded: (file: string) => boolean;
  readonly allowedSet: ReadonlySet<string>;
  readonly findings: Finding[];
}

function hasUnapprovedOverrides(ctx: ConfigWalkContext, rel: string, entry: fs.Dirent): boolean {
  if (
    !rel.endsWith("/package.json") ||
    !entry.isFile() ||
    ctx.config.explicitToolConfigs.includes(rel)
  )
    return false;
  const pkg: unknown = JSON.parse(fs.readFileSync(path.join(ctx.root, rel), "utf8"));
  return (
    isRecord(pkg) && ("overrides" in pkg || (isRecord(pkg["pnpm"]) && "overrides" in pkg["pnpm"]))
  );
}

function handleConfigEntry(ctx: ConfigWalkContext, relDir: string, entry: fs.Dirent): void {
  const childRel = relDir.length === 0 ? entry.name : normalizeRelPath(`${relDir}/${entry.name}`);
  if (ctx.excluded(childRel)) {
    return;
  }
  if (entry.isDirectory() && !entry.isSymbolicLink()) {
    walkConfigsInDir(ctx, childRel);
    return;
  }
  const isCheckable = entry.isFile() || entry.isSymbolicLink();
  if (
    isCheckable &&
    isShadowConfigName(entry.name, childRel) &&
    (!ctx.allowedSet.has(childRel) || hasUnapprovedOverrides(ctx, childRel, entry))
  ) {
    pushShadowFinding(ctx.findings, childRel);
  }
}

function walkConfigsInDir(ctx: ConfigWalkContext, relDir: string): void {
  const absDir = relDir.length === 0 ? ctx.root : path.join(ctx.root, relDir);
  if (!fs.existsSync(absDir) || !fs.lstatSync(absDir).isDirectory()) {
    return;
  }
  if (
    relDir.length > 0 &&
    (fs.lstatSync(path.join(absDir, ".git"), { throwIfNoEntry: false }) || isEmbeddedGitDir(absDir))
  ) {
    ctx.findings.push(
      createFinding({
        rule: "no-embedded-git-repo",
        path: relDir,
        line: 1,
        blocking: true,
        message: `Embedded git repository detected at '${relDir}'. Remove nested git metadata from the workspace.`,
      }),
    );
    return;
  }
  const entries = fs
    .readdirSync(absDir, { withFileTypes: true })
    .toSorted((a, b) => a.name.localeCompare(b.name));
  for (const entry of entries) {
    handleConfigEntry(ctx, relDir, entry);
  }
}

/**
 * Scan repository tree for unallowlisted shadow configs (including symlinks) and embedded git dirs.
 */
export function checkShadowToolConfigsOnDisk(
  root: string,
  config: SlopGuardConfig,
): readonly Finding[] {
  const findings: Finding[] = [];
  walkConfigsInDir(
    {
      root,
      config,
      excluded: diskExclusions(root, config),
      allowedSet: new Set(config.allowedToolConfigs.map((item) => normalizeRelPath(item))),
      findings,
    },
    "",
  );
  return findings;
}

function detectEmbeddedGitDirsInTree(treePaths: readonly string[]): readonly string[] {
  const byDir = new Map<string, Set<string>>();
  for (const rawPath of treePaths) {
    const rel = normalizeRelPath(rawPath);
    const parts = rel.split("/");
    if (parts.length < 2) {
      continue;
    }
    const parent = parts.slice(0, -1).join("/");
    const name = parts[parts.length - 1] ?? "";
    const existing = byDir.get(parent) ?? new Set<string>();
    existing.add(name);
    byDir.set(parent, existing);
    if (parts.length >= 3) {
      const grandParent = parts.slice(0, -2).join("/");
      const dirName = parts[parts.length - 2] ?? "";
      if (dirName === "objects" || dirName === "refs") {
        const gpSet = byDir.get(grandParent) ?? new Set<string>();
        gpSet.add(`${dirName}/`);
        byDir.set(grandParent, gpSet);
      }
    }
  }
  return [...byDir.entries()]
    .filter(([, entries]) => entries.has("HEAD") && entries.has("config"))
    .map(([dir]) => dir)
    .toSorted();
}

/**
 * Check a git tree snapshot's file list for unallowlisted shadow configs and embedded git repos.
 */
export function checkShadowToolConfigsInTree(
  treePaths: readonly string[],
  config: SlopGuardConfig,
): readonly Finding[] {
  const allowedSet = new Set(config.allowedToolConfigs.map((item) => normalizeRelPath(item)));
  const findings: Finding[] = [];
  for (const embeddedDir of detectEmbeddedGitDirsInTree(treePaths)) {
    findings.push(
      createFinding({
        rule: "no-embedded-git-repo",
        path: embeddedDir,
        line: 1,
        blocking: true,
        message: `Embedded git repository detected at '${embeddedDir}'.`,
      }),
    );
  }
  for (const rawPath of [...treePaths].toSorted()) {
    const relPath = normalizeRelPath(rawPath);
    const baseName = path.posix.basename(relPath);
    if (isShadowConfigName(baseName, relPath) && !allowedSet.has(relPath)) {
      pushShadowFinding(findings, relPath);
    }
  }
  return findings;
}

/**
 * Flag git-tracked files that are matched by .gitignore (silently skipped by oxlint).
 */
export function checkTrackedGitignoredFiles(root: string): readonly Finding[] {
  const findings: Finding[] = [];
  for (const rawPath of listTrackedGitignoredFiles(root)) {
    const relPath = normalizeRelPath(rawPath);
    findings.push(
      createFinding({
        rule: "tracked-gitignored-file",
        path: relPath,
        line: 1,
        blocking: true,
        message: `Tracked file '${relPath}' is ignored by .gitignore and can evade linters.`,
      }),
    );
  }
  return findings;
}

function changedPolicy(root: string, commit: string, file: string): boolean {
  const dest = path.join(root, file);
  const stat = fs.lstatSync(dest, { throwIfNoEntry: false });
  const previous = gitShowOptionalAtCommit(root, commit, file);
  if (!stat) return previous !== null;
  return !stat.isFile() || previous !== fs.readFileSync(dest, "utf8");
}

function checkProtectedAncestors(
  root: string,
  paths: readonly string[],
  base: ReadonlySet<string>,
  changed: Set<string>,
): void {
  for (const file of paths) {
    let prefix = "";
    for (const part of file.split("/")) {
      prefix = path.posix.join(prefix, part);
      const stat = fs.lstatSync(path.join(root, prefix), { throwIfNoEntry: false });
      if (!stat) break;
      if (stat.isDirectory()) continue;
      if (!base.has(prefix)) changed.add(prefix);
      break;
    }
  }
}

/**
 * Flag modifications to protected rubric/config/workflow paths relative to `baseSha` (scoped + repo-wide).
 */
export function checkProtectedConfigChanges(
  root: string,
  baseSha: string,
  config: SlopGuardConfig,
  protectConfigs: boolean,
): readonly Finding[] {
  const changed = gitDiffChangedPaths(root, baseSha);
  const policies = ["slop-guard.toml", "waivers.toml"];
  const files = listGitTreeFiles(root, baseSha);
  const paths = protectConfigs
    ? [...protectExtends(root, baseSha, files, config.protectedPaths)]
    : [];
  const candidates = new Set(changed.scoped);
  const tracked = new Set(files);
  const weakened = weakenedShimPaths(root, baseSha, config, changed.scoped, tracked);
  checkProtectedAncestors(root, paths, tracked, candidates);
  for (const file of policies) {
    if (!candidates.has(file) && changedPolicy(root, baseSha, file)) {
      candidates.add(file);
    }
  }
  if (protectConfigs) {
    for (const file of changed.repoWide) candidates.add(file);
  }
  return [...candidates]
    .filter(
      (file) =>
        weakened.has(file) ||
        policies.includes(file) ||
        isUnderAny(file, paths) ||
        paths.some((protectedPath) => protectedPath.startsWith(file + "/")),
    )
    .toSorted()
    .map((file) =>
      createFinding({
        rule: "protected-config-modified",
        path: file,
        line: 1,
        blocking: true,
        message: weakened.has(file)
          ? "A surviving shim weakened or removed its retirement trigger. Restore it or obtain owner review and re-run with --allow-config-changes."
          : file === "slop-guard.toml" &&
              !config.hasTsPolicy &&
              fs.existsSync(path.join(root, file))
            ? "The base has no slop-guard policy for TypeScript. This looks like first adoption. An owner should review slop-guard.toml and re-run with --allow-config-changes."
            : `Protected rubric/config path '${file}' modified without --allow-config-changes.`,
      }),
    );
}
