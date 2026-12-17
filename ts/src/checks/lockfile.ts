/**
 * Importer-scoped lockfile resolution for `pnpm-lock.yaml` (v9) and `package-lock.json` (v2/v3).
 */

import path from "node:path";
import semver from "semver";
import { parse as parseYaml } from "yaml";
import { normalizeRelPath, type AuthoritativeLockfile } from "../config.ts";
import { isRecord } from "../syntax.ts";

export interface LockfileSnapshot {
  readonly kind: "pnpm" | "npm" | "conflict" | "unsupported" | "none";
  readonly filePath: string | null;
  readonly importerPrefix: string;
  readonly pnpmImporters: ReadonlyMap<string, ReadonlyMap<string, string>>;
  readonly npmPackagesByPath: ReadonlyMap<string, string>;
  readonly parseError: string | null;
}

export type VersionLookupResult =
  | { readonly status: "resolved"; readonly version: string; readonly importer: string }
  | { readonly status: "error"; readonly reason: string };

const DEP_GROUPS = ["dependencies", "devDependencies", "optionalDependencies", "peerDependencies"];
const CONFLICT_PREFIX = "__CONFLICT__:";

function makeSnapshot(
  kind: LockfileSnapshot["kind"],
  filePath: string | null,
  importerPrefix: string,
  parseError: string | null,
): LockfileSnapshot {
  return {
    kind,
    filePath,
    importerPrefix,
    pnpmImporters: new Map(),
    npmPackagesByPath: new Map(),
    parseError,
  };
}

function stripPeerAndBuildSuffixes(rawVersion: string): string {
  const withoutPeers = (rawVersion.split("(")[0] ?? rawVersion).trim();
  if (withoutPeers.startsWith("npm:")) {
    const lastAt = withoutPeers.lastIndexOf("@");
    return lastAt > 4 ? withoutPeers.slice(lastAt + 1) : withoutPeers;
  }
  return withoutPeers;
}

function extractImporterDeps(importerVal: Record<string, unknown>): ReadonlyMap<string, string> {
  const deps = new Map<string, string>();
  for (const group of DEP_GROUPS) {
    const groupObj = importerVal[group];
    if (!isRecord(groupObj)) {
      continue;
    }
    for (const [pkgName, entry] of Object.entries(groupObj)) {
      const version =
        isRecord(entry) && typeof entry["version"] === "string"
          ? entry["version"]
          : typeof entry === "string"
            ? entry
            : null;
      if (version === null) {
        continue;
      }
      const prev = deps.get(pkgName);
      if (prev !== undefined && prev !== version) {
        deps.set(pkgName, `${CONFLICT_PREFIX}${prev} vs ${version}`);
      } else {
        deps.set(pkgName, version);
      }
    }
  }
  return deps;
}

function parsePnpmLock(text: string, importerPrefix: string): LockfileSnapshot {
  try {
    const parsed = parseYaml(text);
    if (!isRecord(parsed)) {
      return makeSnapshot(
        "pnpm",
        "pnpm-lock.yaml",
        importerPrefix,
        "pnpm-lock.yaml root is not a YAML mapping",
      );
    }
    const importers = new Map<string, ReadonlyMap<string, string>>();
    const rawImporters = parsed["importers"];
    if (isRecord(rawImporters)) {
      for (const [importerKey, importerVal] of Object.entries(rawImporters)) {
        if (isRecord(importerVal)) {
          const normKey = normalizeRelPath(importerKey === "." ? "" : importerKey);
          importers.set(normKey, extractImporterDeps(importerVal));
        }
      }
    }
    return {
      ...makeSnapshot("pnpm", "pnpm-lock.yaml", importerPrefix, null),
      pnpmImporters: importers,
    };
  } catch (error: unknown) {
    const msg = error instanceof Error ? error.message : String(error);
    return makeSnapshot(
      "pnpm",
      "pnpm-lock.yaml",
      importerPrefix,
      `Failed to parse pnpm-lock.yaml: ${msg}`,
    );
  }
}

function parseNpmLock(text: string, importerPrefix: string): LockfileSnapshot {
  try {
    const parsed: unknown = JSON.parse(text);
    if (!isRecord(parsed)) {
      return makeSnapshot(
        "npm",
        "package-lock.json",
        importerPrefix,
        "package-lock.json root is not a JSON object",
      );
    }
    const packagesByPath = new Map<string, string>();
    const rawPackages = parsed["packages"];
    if (isRecord(rawPackages)) {
      for (const [pkgPath, entry] of Object.entries(rawPackages)) {
        if (isRecord(entry) && typeof entry["version"] === "string") {
          packagesByPath.set(normalizeRelPath(pkgPath), entry["version"]);
        }
      }
    }
    return {
      ...makeSnapshot("npm", "package-lock.json", importerPrefix, null),
      npmPackagesByPath: packagesByPath,
    };
  } catch (error: unknown) {
    const msg = error instanceof Error ? error.message : String(error);
    return makeSnapshot(
      "npm",
      "package-lock.json",
      importerPrefix,
      `Failed to parse package-lock.json: ${msg}`,
    );
  }
}

interface LockfileInputs {
  readonly pnpmLockText: string | null;
  readonly packageLockText: string | null;
  readonly unsupportedLockName: string | null;
  readonly importerPrefix?: string;
  readonly authoritativeLockfile?: AuthoritativeLockfile | null;
}

function parseExplicitAuthoritativeLock(
  authoritative: AuthoritativeLockfile,
  inputs: LockfileInputs,
  importerPrefix: string,
): LockfileSnapshot {
  if (inputs.unsupportedLockName !== null) {
    return makeSnapshot(
      "conflict",
      inputs.unsupportedLockName,
      importerPrefix,
      `Unrecognized lockfile '${inputs.unsupportedLockName}' conflicts with authoritative_lockfile '${authoritative}'.`,
    );
  }
  const text = authoritative === "pnpm-lock.yaml" ? inputs.pnpmLockText : inputs.packageLockText;
  if (text === null) {
    return makeSnapshot(
      "conflict",
      authoritative,
      importerPrefix,
      `Declared authoritative_lockfile '${authoritative}' is missing from repository root.`,
    );
  }
  return authoritative === "pnpm-lock.yaml"
    ? parsePnpmLock(text, importerPrefix)
    : parseNpmLock(text, importerPrefix);
}

function detectImplicitConflict(
  inputs: LockfileInputs,
  importerPrefix: string,
): LockfileSnapshot | null {
  if (inputs.pnpmLockText !== null && inputs.packageLockText !== null) {
    return makeSnapshot(
      "conflict",
      "pnpm-lock.yaml",
      importerPrefix,
      'Conflicting lockfiles found (`pnpm-lock.yaml` and `package-lock.json`). Keep a single lockfile, or declare `authoritative_lockfile = "pnpm-lock.yaml"` (or `"package-lock.json"`) in base `slop-guard.toml`.',
    );
  }
  if (
    inputs.unsupportedLockName !== null &&
    (inputs.pnpmLockText !== null || inputs.packageLockText !== null)
  ) {
    const existing = inputs.pnpmLockText !== null ? "pnpm-lock.yaml" : "package-lock.json";
    return makeSnapshot(
      "conflict",
      inputs.unsupportedLockName,
      importerPrefix,
      `Conflicting lockfiles found ('${inputs.unsupportedLockName}' alongside '${existing}').`,
    );
  }
  return null;
}

/**
 * Parse lockfile contents from disk or git tree snapshot, rejecting unconfigured conflicting lockfiles.
 */
export function parseLockfileSnapshot(inputs: LockfileInputs): LockfileSnapshot {
  const importerPrefix = normalizeRelPath(inputs.importerPrefix ?? "");
  if (inputs.authoritativeLockfile !== undefined && inputs.authoritativeLockfile !== null) {
    return parseExplicitAuthoritativeLock(inputs.authoritativeLockfile, inputs, importerPrefix);
  }
  const conflict = detectImplicitConflict(inputs, importerPrefix);
  if (conflict !== null) {
    return conflict;
  }
  if (inputs.pnpmLockText !== null) {
    return parsePnpmLock(inputs.pnpmLockText, importerPrefix);
  }
  if (inputs.packageLockText !== null) {
    return parseNpmLock(inputs.packageLockText, importerPrefix);
  }
  if (inputs.unsupportedLockName !== null) {
    return makeSnapshot(
      "unsupported",
      inputs.unsupportedLockName,
      importerPrefix,
      `Unsupported lockfile '${inputs.unsupportedLockName}'. Only pnpm-lock.yaml and package-lock.json are supported for semver shim retirement.`,
    );
  }
  return makeSnapshot("none", null, importerPrefix, null);
}

function findOwningPnpmImporter(
  shimRelPath: string,
  importers: ReadonlyMap<string, ReadonlyMap<string, string>>,
): string {
  const norm = normalizeRelPath(shimRelPath);
  let best = "";
  for (const importerKey of importers.keys()) {
    if (
      importerKey.length > best.length &&
      (norm === importerKey || norm.startsWith(`${importerKey}/`))
    ) {
      best = importerKey;
    }
  }
  return best;
}

function resolveNearestNpmVersion(
  shimRelPath: string,
  pkgName: string,
  packagesByPath: ReadonlyMap<string, string>,
): { readonly version: string; readonly importer: string } | null {
  const normDir = normalizeRelPath(path.posix.dirname(normalizeRelPath(shimRelPath)));
  const segments = normDir.length > 0 && normDir !== "." ? normDir.split("/") : [];
  for (let len = segments.length; len >= 0; len -= 1) {
    const prefix = segments.slice(0, len).join("/");
    const candidate =
      prefix.length > 0 ? `${prefix}/node_modules/${pkgName}` : `node_modules/${pkgName}`;
    const version = packagesByPath.get(candidate);
    if (version !== undefined) {
      return { version, importer: prefix.length > 0 ? prefix : "." };
    }
  }
  return null;
}

function validateResolvedRawVersion(
  pkgName: string,
  rawVersion: string,
  importer: string,
): VersionLookupResult {
  if (rawVersion.startsWith(CONFLICT_PREFIX)) {
    return {
      status: "error",
      reason: `Package '${pkgName}' has conflicting versions across dependency groups (${rawVersion.slice(CONFLICT_PREFIX.length)}) in importer '${importer || "."}'.`,
    };
  }
  const trimmed = rawVersion.trim();
  if (/^(?:workspace:|link:|file:|portal:|patch:)/i.test(trimmed)) {
    return {
      status: "error",
      reason: `Package '${pkgName}' resolves to local/protocol ref '${trimmed}' in importer '${importer || "."}'; use \`Remove when: review-by: YYYY-MM-DD\`.`,
    };
  }
  const parsed = semver.parse(stripPeerAndBuildSuffixes(trimmed));
  if (parsed === null) {
    return {
      status: "error",
      reason: `Package '${pkgName}' has non-semver version '${rawVersion}' in lockfile.`,
    };
  }
  return { status: "resolved", version: parsed.version, importer: importer || "." };
}

/**
 * Resolve a package's installed semver version scoped to the shim file's owning importer.
 */
export function resolveInstalledPackageVersion(
  snapshot: LockfileSnapshot,
  shimRelPath: string,
  pkgName: string,
): VersionLookupResult {
  if (snapshot.parseError !== null) {
    return { status: "error", reason: snapshot.parseError };
  }
  if (snapshot.kind === "none") {
    return {
      status: "error",
      reason: `No supported lockfile (pnpm-lock.yaml or package-lock.json) found to verify '${pkgName}'.`,
    };
  }
  const scopedPath =
    snapshot.importerPrefix.length > 0
      ? normalizeRelPath(`${snapshot.importerPrefix}/${shimRelPath}`)
      : shimRelPath;
  if (snapshot.kind === "pnpm") {
    const importer = findOwningPnpmImporter(scopedPath, snapshot.pnpmImporters);
    const deps = snapshot.pnpmImporters.get(importer) ?? snapshot.pnpmImporters.get("");
    const rawVersion = deps?.get(pkgName);
    if (rawVersion === undefined) {
      const label = importer.length > 0 ? importer : ".";
      return {
        status: "error",
        reason: `Package '${pkgName}' not found in pnpm-lock.yaml importer '${label}' (for '${path.posix.dirname(scopedPath)}').`,
      };
    }
    return validateResolvedRawVersion(pkgName, rawVersion, importer);
  }
  const npmHit = resolveNearestNpmVersion(scopedPath, pkgName, snapshot.npmPackagesByPath);
  if (npmHit === null) {
    return {
      status: "error",
      reason: `Package '${pkgName}' not found in package-lock.json for '${path.posix.dirname(scopedPath)}'.`,
    };
  }
  return validateResolvedRawVersion(pkgName, npmHit.version, npmHit.importer);
}
