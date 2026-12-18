import fs from "node:fs";
import path from "node:path";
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

function readHead(root: string, file: string): ParsedSource | null {
  let current = root;
  for (const part of file.split("/")) {
    current = path.join(current, part);
    const stat = fs.lstatSync(current, { throwIfNoEntry: false });
    if (!stat || stat.isSymbolicLink()) return null;
  }
  if (!fs.statSync(current).isFile()) return null;
  return parseSource(file, fs.readFileSync(current, "utf8"));
}

function body(parsed: ParsedSource): string {
  const first = parsed.comments[0];
  return parsed.text.slice(extractLeadingJsDoc(parsed) === null ? 0 : first?.end).trim();
}

function unstagedMoves(
  root: string,
  added: readonly string[],
  deleted: ReadonlyMap<string, Trigger>,
  paths: Set<string>,
): void {
  if (!deleted.size) return;
  for (const file of added) {
    const head = readHead(root, file);
    if (!head) continue;
    const before = deleted.get(body(head));
    if (before && weakened(before, trigger(head))) paths.add(file);
  }
}

/**
 * Follow Git renames, then match unchanged implementations for unstaged moves and short files.
 */
export function weakenedShimPaths(
  root: string,
  baseSha: string,
  config: SlopGuardConfig,
  changed: readonly string[],
  files: ReadonlySet<string>,
): ReadonlySet<string> {
  const paths = new Set<string>();
  if (!config.shimPaths.length) return paths;
  const renames = gitDiffRenames(root, baseSha);
  const deleted = new Map<string, Trigger>();
  const added: string[] = [];
  for (const file of changed) {
    const old = renames.get(file) ?? file;
    if (!isUnderAny(old, config.shimPaths) || !/\.(?:[cm]?[jt]sx?|svelte)$/i.test(old)) continue;
    if (!files.has(old)) {
      added.push(file);
      continue;
    }
    const text = gitShowOptionalAtCommit(root, baseSha, old);
    if (!text) continue;
    const parsed = parseSource(old, text);
    const before = trigger(parsed);
    if (!before) continue;
    const head = readHead(root, file);
    if (!head) deleted.set(body(parsed), before);
    else if (weakened(before, trigger(head))) paths.add(file);
  }
  unstagedMoves(root, added, deleted, paths);
  return paths;
}
