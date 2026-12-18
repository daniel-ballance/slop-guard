import semver from "semver";
import { isUnderAny, type SlopGuardConfig } from "../config.ts";
import { gitDiffRenames, gitShowOptionalAtCommit } from "../git.ts";
import { parseSource, type ParsedSource } from "../syntax.ts";

export const SHIM_TAG_RE = /SHIM\(([^)\s]+)\):[ \t]*([^\r\n]+)/;
export const REMOVE_WHEN_RE = /Remove\s+when:[ \t]*([^\r\n]+)/i;
export const REMOVE_DATE_RE = /^review-by:\s*(\d{4}-\d{2}-\d{2})$/i;
export const REMOVE_PKG_RE = /^(@?[A-Za-z0-9_.-]+(?:\/[A-Za-z0-9_.-]+)?)\s*(>=|>)\s*([^\s,;]+)$/;
export function extractLeadingJsDoc(parsed: ParsedSource): string | null {
  for (const comment of parsed.comments) {
    if (comment.type !== "Block" || !comment.value.startsWith("*")) {
      continue;
    }
    const prefix = parsed.text.slice(0, comment.start).replace(/^#![^\r\n]*\r?\n?/, "");
    if (prefix.trim().length === 0) {
      return comment.value
        .split(/\r?\n/)
        .map((line) => line.replace(/^\s*\*+\s?/, "").trim())
        .join("\n");
    }
  }
  return null;
}

type Trigger = { pkg: string } & ({ date: string } | { version: string; inclusive: boolean });

function trigger(parsed: ParsedSource): Trigger | null {
  const doc = extractLeadingJsDoc(parsed) ?? "";
  const pkg = SHIM_TAG_RE.exec(doc)?.[1];
  const raw = REMOVE_WHEN_RE.exec(doc)?.[1]?.trim();
  if (!pkg || !raw) return null;
  const date = REMOVE_DATE_RE.exec(raw)?.[1];
  if (date) return { pkg, date };
  const match = REMOVE_PKG_RE.exec(raw);
  if (!match) return null;
  const version = semver.valid(match[3]);
  return version && match[1] === pkg ? { pkg, version, inclusive: match[2] === ">=" } : null;
}

function weakened(before: Trigger, after: Trigger | null): boolean {
  if (!after || before.pkg !== after.pkg) return true;
  if ("date" in before) return !("date" in after) || after.date > before.date;
  if ("date" in after) return true;
  const cmp = semver.compare(after.version, before.version);
  return cmp > 0 || (cmp === 0 && before.inclusive && !after.inclusive);
}

/**
 * A deletion can hide a move even when both the tag and body have changed.
 */
export function weakenedShimPaths(
  root: string,
  baseSha: string,
  config: SlopGuardConfig,
  changed: readonly string[],
  inputs: { files: ReadonlySet<string>; read: (file: string) => string | null },
): ReadonlySet<string> {
  const { files, read } = inputs;
  const paths = new Set<string>();
  if (!config.shimPaths.length) return paths;
  const renames = gitDiffRenames(root, baseSha);
  const shim = (file: string) =>
    isUnderAny(file, config.shimPaths) && /\.(?:[cm]?[jt]sx?|svelte)$/i.test(file);
  function prior(old: string) {
    if (!files.has(old) || !shim(old)) return null;
    const text = gitShowOptionalAtCommit(root, baseSha, old);
    return text && trigger(parseSource(old, text));
  }
  const deleted = changed.some((file) => shim(file) && files.has(file) && read(file) === null);

  for (const file of changed) {
    const old = renames.get(file) ?? file;
    if (!shim(old) && !shim(file)) continue;
    const text = read(file);
    if (text === null) continue;
    if (deleted && shim(file)) {
      paths.add(file);
      continue;
    }
    const before = prior(old);
    if (before && weakened(before, trigger(parseSource(file, text)))) paths.add(file);
  }

  return paths;
}
