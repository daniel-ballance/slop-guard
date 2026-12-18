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
  const posix = path.sep === "/" ? raw : raw.replaceAll("\\", "/");
  return posix.replace(/^\.\//, "").replace(/^\/+|\/+$/g, "");
}

function workspaceSegments(pattern: string): string[] {
  const parts = normalizeRelPath(pattern).split("/");
  if (
    parts[0]?.startsWith("!") ||
    pattern.includes("\0") ||
    path.win32.isAbsolute(pattern) ||
    parts.some(
      (part) =>
        !part || part === ".." || part === "." || (part !== "*" && /[\\*?{}[\]]/.test(part)),
    )
  ) {
    throw new Error(
      `Unsupported workspace pattern '${pattern}'. Use literal segments or single-segment * wildcards.`,
    );
  }
  return parts;
}

function matchesSegment(segment: string, part: string | undefined): boolean {
  return part === "*" ? !segment.startsWith(".") && segment !== "node_modules" : segment === part;
}

function expandPatternOnDisk(
  root: string,
  parts: readonly string[],
  submodules?: ReadonlySet<string>,
): string[] {
  let dirs = [""];
  for (const part of parts) {
    const next: string[] = [];
    for (const dir of dirs) {
      for (const entry of fs.readdirSync(path.join(root, dir), { withFileTypes: true })) {
        if (!entry.isDirectory() || !matchesSegment(entry.name, part)) continue;
        const candidate = path.posix.join(dir, entry.name);
        if (!submodules?.has(candidate)) next.push(candidate);
      }
    }
    dirs = next;
  }
  return dirs;
}

function expandPatternInTree(files: readonly string[], parts: readonly string[]): string[] {
  const dirs = new Set<string>();
  for (const file of files) {
    const segments = file.split("/");
    if (segments.length <= parts.length) continue;
    const dir = segments.slice(0, parts.length);
    if (dir.every((segment, i) => matchesSegment(segment, parts[i]))) dirs.add(dir.join("/"));
  }
  return [...dirs];
}

function extractWorkspacePatterns(
  workspaceYamlText: string | null,
  packageJsonText: string | null,
  logLevel: "error" | "warn",
): readonly string[] {
  if (workspaceYamlText !== null) {
    const parsed = parseYaml(workspaceYamlText, { logLevel });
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
  options: {
    readonly submodules?: ReadonlySet<string>;
    readonly workspaceLogLevel?: "error" | "warn";
  } = {},
): readonly string[] {
  const patterns = extractWorkspacePatterns(
    workspaceYamlText,
    packageJsonText,
    options.workspaceLogLevel ?? "warn",
  );
  const resolved = new Set<string>();
  for (const pat of patterns) {
    const clean = workspaceSegments(pat);
    const matched =
      treePaths !== null
        ? expandPatternInTree(treePaths, clean)
        : expandPatternOnDisk(root, clean, options.submodules);
    for (const member of matched) {
      resolved.add(member);
    }
  }
  return [...resolved].toSorted();
}

const TEST_DIR_CANDIDATES: readonly string[] = ["tests", "test", "__tests__"];

export function dirExists(
  root: string,
  rel: string,
  treePaths: readonly string[] | null,
  submodules?: ReadonlySet<string>,
): boolean {
  if (treePaths !== null) {
    return treePaths.some((p) => p.startsWith(`${rel}/`));
  }
  if (submodules?.has(rel)) return false;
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
  submodules?: ReadonlySet<string>,
): readonly string[] {
  if (workspaceMembers.length > 0) {
    const roots = workspaceMembers.map((member) =>
      dirExists(root, `${member}/src`, treePaths, submodules) ? `${member}/src` : member,
    );
    if (dirExists(root, "src", treePaths, submodules)) {
      roots.push("src");
    }
    return [...new Set(roots)].toSorted();
  }
  return dirExists(root, "src", treePaths, submodules) ? ["src"] : [];
}

/**
 * Infer default test roots across repo root and declared workspace members (disk or git tree).
 */
export function detectTestRoots(
  root: string,
  workspaceMembers: readonly string[],
  treePaths: readonly string[] | null = null,
  submodules?: ReadonlySet<string>,
): readonly string[] {
  const roots = new Set<string>();
  for (const name of TEST_DIR_CANDIDATES) {
    if (dirExists(root, name, treePaths, submodules)) {
      roots.add(name);
    }
  }
  for (const member of workspaceMembers) {
    for (const name of TEST_DIR_CANDIDATES) {
      const candidate = normalizeRelPath(`${member}/${name}`);
      if (dirExists(root, candidate, treePaths, submodules)) {
        roots.add(candidate);
      }
    }
  }
  return [...roots].toSorted();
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
  if (fs.existsSync(path.join(root, ".git"))) return null;
  let current = path.dirname(path.resolve(root));
  for (;;) {
    if (
      fs.existsSync(path.join(current, "slop-guard.toml")) ||
      fs.existsSync(path.join(current, "pnpm-workspace.yaml"))
    ) {
      return current;
    }
    const pkg = path.join(current, "package.json");
    if (fs.lstatSync(pkg, { throwIfNoEntry: false })?.isFile()) {
      const rel = normalizeRelPath(path.relative(current, root));
      const members = detectWorkspaceMembers(current, null, fs.readFileSync(pkg, "utf8"));
      if (members.some((member) => rel === member || rel.startsWith(member + "/"))) return current;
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
