import { APPROVAL_FILE } from "./approval-record.ts";
import fs from "node:fs";
import path from "node:path";
import { normalizeRelPath } from "./workspaces.ts";

export interface PolicyTree {
  readonly root: string;
  readonly files: readonly string[] | null;
}

/**
 * Normalize explicit policy paths separately from literal file names supplied by Git.
 */
export function policyPath(raw: string, key: string, tree?: PolicyTree): string {
  const value = raw.trim();
  const normalized = normalizeRelPath(value);
  const error = `[ts].${key} contains invalid path ${JSON.stringify(raw)}`;
  if (
    !normalized ||
    path.win32.isAbsolute(value) ||
    /^[a-z]:/i.test(value) ||
    /[\\*?{}[\]\0]/.test(value) ||
    normalized.split("/").some((part) => !part || part === ".." || part === ".")
  ) {
    throw new Error(error);
  }
  if (normalized === APPROVAL_FILE && /(?:protected_paths|tool_configs)$/.test(key))
    return normalized;
  if (tree && !matchesEntry(tree, key, value, normalized)) {
    throw new Error(`${error}: no matching file in the trusted tree.`);
  }
  return key === "allowed_js_paths" && value.endsWith("/") ? normalized + "/" : normalized;
}

function matchesEntry(tree: PolicyTree, key: string, value: string, rel: string): boolean {
  const protectedPath = key.endsWith("protected_paths");
  if (protectedPath && value.endsWith("/")) return true;
  const exact = key.endsWith("tool_configs") || key === "allowed_ambient_paths";
  if (tree.files !== null) {
    return (
      tree.files.includes(rel) || (!exact && tree.files.some((file) => file.startsWith(rel + "/")))
    );
  }
  const stat = fs.lstatSync(path.join(tree.root, rel), { throwIfNoEntry: false });
  return Boolean(stat?.isFile() || (!exact && stat?.isDirectory()));
}

/**
 * Read files below the physical root without following links in any descendant component.
 */
export function diskReader(root: string, submodules?: ReadonlySet<string>) {
  const base = fs.realpathSync(root);
  return (file: string) => {
    const full = path.resolve(base, file);
    if (!full.startsWith(base + path.sep)) return null;
    let current = base;
    for (const part of path.relative(base, full).split(path.sep)) {
      current = path.join(current, part);
      const stat = fs.lstatSync(current, { throwIfNoEntry: false });
      if (!stat || stat.isSymbolicLink()) return null;
      if (current === full) return stat.isFile() ? fs.readFileSync(full, "utf8") : null;
      if (!stat.isDirectory() || submodules?.has(normalizeRelPath(path.relative(base, current))))
        return null;
    }
    return null;
  };
}
