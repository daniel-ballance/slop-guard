import { isUnderAny, type SlopGuardConfig } from "./config.ts";
import { GitTrustError, readBlobBatch, runGit, gitShowOptionalAtCommit } from "./git.ts";

interface Blob {
  readonly id: string;
  readonly size: number;
  readonly name: string;
}

function readGroup(root: string, group: readonly Blob[], cache: Map<string, string>) {
  const output = readBlobBatch(
    root,
    group.map((file) => file.id),
  );
  let offset = 0;
  for (const { name, id, size } of group) {
    const start = output.indexOf(10, offset) + 1;
    const end = start + size;
    if (
      !start ||
      output.toString("ascii", offset, start - 1) !== id + " blob " + String(size) ||
      output[end] !== 10
    )
      throw new GitTrustError("Unexpected git cat-file response for " + name);
    cache.set(name, output.toString("utf8", start, end));
    offset = end + 1;
  }
}

function regularBlob(mode: string | undefined, type: string | undefined) {
  return mode !== "120000" && type === "blob";
}
function shouldRead(name: string, config: SlopGuardConfig, roots: readonly string[]) {
  return (
    isUnderAny(name, config.protectedPaths) ||
    isUnderAny(name, config.allowedToolConfigs) ||
    (/\.(?:[cm]?[jt]sx?|svelte)$/i.test(name) &&
      isUnderAny(name, roots) &&
      !isUnderAny(name, config.excludePaths))
  );
}

/**
 * Batch by immutable object ID so even paths containing newlines are unambiguous.
 * Only retain relevant inputs, with uncommon inherited manifests fetched on demand.
 */
export function commitReader(root: string, sha: string, config: SlopGuardConfig, source: boolean) {
  const result = runGit(root, ["ls-tree", "-rlz", sha, "--", "."]);
  if (!result.ok) throw new GitTrustError("Failed to enumerate snapshot: " + result.stderr);
  const cache = new Map<string, string>();
  const names = new Set<string>();
  let group: Blob[] = [];
  let bytes = 0;
  const roots = source ? [...config.sourceRoots, ...config.testRoots] : [];
  for (const entry of result.stdout.split("\0")) {
    if (!entry) continue;
    const tab = entry.indexOf("\t");
    const name = entry.slice(tab + 1);
    const [mode, type, id, length] = entry.slice(0, tab).split(/\s+/);
    if (!id || !regularBlob(mode, type)) continue;
    names.add(name);
    if (!shouldRead(name, config, roots)) continue;
    const size = Number(length);
    if (size > 64 * 1024 * 1024) continue;
    if (group.length >= 2048 || bytes + size > 64 * 1024 * 1024) {
      readGroup(root, group, cache);
      group = [];
      bytes = 0;
    }
    group.push({ id, name, size });
    bytes += size;
  }
  if (group.length) readGroup(root, group, cache);
  return (file: string) =>
    names.has(file) ? (cache.get(file) ?? gitShowOptionalAtCommit(root, sha, file)) : null;
}
