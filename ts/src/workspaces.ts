/**
 * Workspace member and source-root discovery for pnpm and npm repositories (disk or git tree).
 */

import fs from "node:fs";
import path from "node:path";
import { parse as parseYaml } from "yaml";
import { isRecord } from "./syntax.ts";

/**
 * Normalize a repo-relative POSIX path without leading or trailing slashes.
 */
export function normalizeRelPath(raw: string): string {
  return raw
    .trim()
    .replaceAll("\\", "/")
    .replace(/^\.\//, "")
    .replace(/^\/+|\/+$/g, "");
}

function expandPatternOnDisk(root: string, clean: string): readonly string[] {
  if (!clean.includes("*")) {
    const full = path.join(root, clean);
    return fs.existsSync(full) && fs.statSync(full).isDirectory() ? [clean] : [];
  }
  const baseDir = clean.replace(/\/\*.*$/, "");
  const fullBase = path.join(root, baseDir);
  if (!fs.existsSync(fullBase) || !fs.statSync(fullBase).isDirectory()) {
    return [];
  }
  return fs
    .readdirSync(fullBase, { withFileTypes: true })
    .filter((entry) => entry.isDirectory() && !entry.name.startsWith("."))
    .map((entry) => normalizeRelPath(`${baseDir}/${entry.name}`))
    .toSorted();
}

function expandPatternInTree(treePaths: readonly string[], clean: string): readonly string[] {
  if (!clean.includes("*")) {
    const prefix = `${clean}/`;
    return treePaths.some((p) => p.startsWith(prefix)) ? [clean] : [];
  }
  const baseDir = clean.replace(/\/\*.*$/, "");
  const prefix = baseDir.length > 0 ? `${baseDir}/` : "";
  const members = new Set<string>();
  for (const rel of treePaths) {
    if (!rel.startsWith(prefix)) {
      continue;
    }
    const rest = rel.slice(prefix.length);
    const firstSeg = rest.split("/")[0] ?? "";
    if (firstSeg.length > 0 && !firstSeg.startsWith(".") && rest.includes("/")) {
      members.add(normalizeRelPath(`${baseDir}/${firstSeg}`));
    }
  }
  return [...members].toSorted();
}

function extractWorkspacePatterns(
  workspaceYamlText: string | null,
  packageJsonText: string | null,
): readonly string[] {
  if (workspaceYamlText !== null) {
    const parsed = parseYaml(workspaceYamlText);
    const pkgs = isRecord(parsed) ? parsed["packages"] : null;
    if (Array.isArray(pkgs)) {
      return pkgs.filter((item): item is string => typeof item === "string");
    }
  }
  if (packageJsonText !== null) {
    const parsed: unknown = JSON.parse(packageJsonText);
    const ws = isRecord(parsed) ? parsed["workspaces"] : null;
    const wsList = Array.isArray(ws) ? ws : isRecord(ws) ? ws["packages"] : null;
    if (Array.isArray(wsList)) {
      return wsList.filter((item): item is string => typeof item === "string");
    }
  }
  return [];
}

/**
 * Discover declared pnpm/npm workspace members from either an immutable git tree or disk.
 */
export function detectWorkspaceMembers(
  root: string,
  workspaceYamlText: string | null,
  packageJsonText: string | null,
  treePaths: readonly string[] | null = null,
): readonly string[] {
  const patterns = extractWorkspacePatterns(workspaceYamlText, packageJsonText);
  const resolved = new Set<string>();
  for (const pat of patterns) {
    const clean = normalizeRelPath(pat);
    if (clean.length === 0 || clean.startsWith("!")) {
      continue;
    }
    const matched =
      treePaths !== null ? expandPatternInTree(treePaths, clean) : expandPatternOnDisk(root, clean);
    for (const member of matched) {
      resolved.add(member);
    }
  }
  return [...resolved].toSorted();
}

const TEST_DIR_CANDIDATES: readonly string[] = ["tests", "test", "__tests__"];

function dirExists(root: string, rel: string, treePaths: readonly string[] | null): boolean {
  if (treePaths !== null) {
    return treePaths.some((p) => p.startsWith(`${rel}/`));
  }
  const abs = path.join(root, rel);
  return fs.existsSync(abs) && fs.statSync(abs).isDirectory();
}

/**
 * Infer default source roots from workspace members (keeping root `src/` if present too).
 */
export function detectSourceRoots(
  root: string,
  workspaceMembers: readonly string[],
  treePaths: readonly string[] | null = null,
): readonly string[] {
  if (workspaceMembers.length > 0) {
    const roots = workspaceMembers.map((member) =>
      dirExists(root, `${member}/src`, treePaths) ? `${member}/src` : member,
    );
    if (dirExists(root, "src", treePaths)) {
      roots.push("src");
    }
    return [...new Set(roots)].toSorted();
  }
  return dirExists(root, "src", treePaths) ? ["src"] : [];
}

/**
 * Infer default test roots across repo root and declared workspace members (disk or git tree).
 */
export function detectTestRoots(
  root: string,
  workspaceMembers: readonly string[],
  treePaths: readonly string[] | null = null,
): readonly string[] {
  const roots = new Set<string>();
  for (const name of TEST_DIR_CANDIDATES) {
    if (dirExists(root, name, treePaths)) {
      roots.add(name);
    }
  }
  for (const member of workspaceMembers) {
    for (const name of TEST_DIR_CANDIDATES) {
      const candidate = normalizeRelPath(`${member}/${name}`);
      if (dirExists(root, candidate, treePaths)) {
        roots.add(candidate);
      }
    }
  }
  return roots.size > 0 ? [...roots].toSorted() : ["tests"];
}

function hasReactDependencyText(pkgJsonText: string | null): boolean {
  if (pkgJsonText === null) {
    return false;
  }
  try {
    const parsed: unknown = JSON.parse(pkgJsonText);
    if (!isRecord(parsed)) {
      return false;
    }
    for (const group of ["dependencies", "devDependencies", "peerDependencies"]) {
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

/**
 * Check root and workspace member package.json files for React dependencies.
 */
export function detectReactInWorkspace(root: string, workspaceMembers: readonly string[]): boolean {
  const candidates = [
    path.join(root, "package.json"),
    ...workspaceMembers.map((member) => path.join(root, member, "package.json")),
  ];
  for (const filePath of candidates) {
    if (fs.existsSync(filePath) && fs.statSync(filePath).isFile()) {
      if (hasReactDependencyText(fs.readFileSync(filePath, "utf8"))) {
        return true;
      }
    }
  }
  return false;
}

/**
 * Locate an ancestor policy or workspace root within the same git repository, if any.
 */
export function findAncestorPolicyRoot(root: string): string | null {
  let current = path.dirname(path.resolve(root));
  for (let depth = 0; depth < 8; depth += 1) {
    if (
      fs.existsSync(path.join(current, "slop-guard.toml")) ||
      fs.existsSync(path.join(current, "pnpm-workspace.yaml"))
    ) {
      return current;
    }
    if (fs.existsSync(path.join(current, ".git"))) {
      return null;
    }
    const parent = path.dirname(current);
    if (parent === current) {
      break;
    }
    current = parent;
  }
  return null;
}
