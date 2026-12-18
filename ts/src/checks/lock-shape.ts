import { parseAllDocuments } from "yaml";
import path from "node:path";
import { isRecord } from "../syntax.ts";

export const DEP_GROUPS = [
  "dependencies",
  "devDependencies",
  "optionalDependencies",
  "peerDependencies",
];

/**
 * Lock paths are relative, with "." for the pnpm root and "" for the npm root.
 */
export function lockPath(key: string, rootKey: string): string {
  if (key === rootKey) return "";
  if (
    path.win32.isAbsolute(key) ||
    key.includes("\\") ||
    key.split("/").some((part) => !part || part === "." || part === "..")
  )
    throw new Error(`Invalid lockfile path '${key}'`);
  return key;
}

function validateNpmGroups(entry: Record<string, unknown>, key: string): void {
  for (const name of DEP_GROUPS) {
    const group = entry[name];
    if (group === undefined) continue;
    if (!isRecord(group) || Object.values(group).some((spec) => typeof spec !== "string")) {
      throw new Error(`Invalid ${name} mapping for '${key}'`);
    }
  }
}

/**
 * Validate importers and installed packages before any shim lookups.
 */
export function npmVersions(raw: unknown): ReadonlyMap<string, string> {
  const packagesByPath = new Map<string, string>();
  if (!isRecord(raw)) throw new Error("Expected packages mapping");
  for (const [key, entry] of Object.entries(raw)) {
    if (!isRecord(entry)) throw new Error(`Invalid package entry '${key}'`);
    const normalized = lockPath(key, "");
    validateNpmGroups(entry, key);
    const version = entry["version"];
    if (
      version === undefined &&
      (!key.split("/").includes("node_modules") || entry["link"] === true)
    )
      continue;
    if (typeof version !== "string" || !version.trim())
      throw new Error(`Invalid version for '${key}'`);
    packagesByPath.set(normalized, version);
  }
  return packagesByPath;
}

const PNPM_VERSIONS = new Set<unknown>([9, "9.0"]);

export function workspaceLock(text: string) {
  const docs = parseAllDocuments(text).map((doc) => {
    if (doc.errors.length) throw doc.errors[0];
    const value: unknown = doc.toJS();
    if (!isRecord(value) || !PNPM_VERSIONS.has(value["lockfileVersion"]))
      throw new Error("Expected lockfileVersion 9.0");
    return value;
  });
  const main = docs.pop();
  for (const preamble of docs) {
    const imports = preamble["importers"];
    const root = isRecord(imports) && Object.keys(imports).length === 1 ? imports["."] : null;
    if (
      !isRecord(root) ||
      !Object.keys(root).length ||
      !Object.entries(root).every(
        ([k, v]) => ["configDependencies", "packageManagerDependencies"].includes(k) && isRecord(v),
      )
    )
      throw new Error("Unexpected pnpm preamble importers");
  }
  return main?.["importers"];
}
