import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { parse as parseToml } from "smol-toml";
import { isRecord } from "./syntax.ts";
import { replaceFile } from "./replace-file.ts";

export const APPROVAL_FILE = "slop-guard.approval";

const HEADER =
  "# Written by `slop-guard approve`. An owner records approval here; do not edit by hand.";

interface Approval {
  readonly digest: string;
  readonly paths: readonly string[];
}

interface Row {
  readonly path: string;
  readonly base: string;
  readonly head: string;
}

export function comparePaths(left: string, right: string) {
  return Buffer.compare(Buffer.from(left), Buffer.from(right));
}

function hasControl(file: string) {
  for (const char of file) {
    const code = char.charCodeAt(0);
    if (code < 32 || code === 127) return true;
  }
  return false;
}

export function validateApprovalPath(file: string) {
  if (hasControl(file)) {
    const name = JSON.stringify(file).replaceAll("\x7f", "\\u007f");
    throw new Error("Protected paths cannot contain ASCII control characters: " + name);
  }
}

export function approvalFor(rows: readonly Row[]): Approval {
  const hash = createHash("sha256");
  const paths: string[] = [];
  for (const row of rows.toSorted((a, b) => comparePaths(a.path, b.path))) {
    validateApprovalPath(row.path);
    paths.push(row.path);
    hash.update(`${row.path}\t${row.base}\t${row.head}\n`);
  }
  return { digest: "sha256:" + hash.digest("hex"), paths };
}

export function matchesApproval(
  record: Approval,
  expected: Approval,
  required: readonly string[],
): boolean {
  const paths = new Set(expected.paths);
  return (
    paths.size > 0 &&
    required.every((file) => paths.has(file)) &&
    record.digest === expected.digest &&
    record.paths.length === expected.paths.length &&
    record.paths.every((file, index) => file === expected.paths[index])
  );
}

function sortedPaths(value: unknown): value is string[] {
  if (
    !Array.isArray(value) ||
    !value.every((item) => typeof item === "string" && !hasControl(item))
  )
    return false;
  return value.every((file, i) => !i || comparePaths(value[i - 1] ?? "", file) < 0);
}

function parseRecord(file: string) {
  const text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(
    fs.readFileSync(file),
  );
  if (text.startsWith("\ufeff"))
    throw new Error(APPROVAL_FILE + " must not begin with a byte order mark.");
  const parsed = parseToml(text);
  for (const key of Object.keys(parsed)) {
    if (key !== "python" && key !== "ts")
      throw new Error("Unexpected top-level key in " + APPROVAL_FILE + ": " + JSON.stringify(key));
  }
  return parsed;
}

export function readApproval(root: string, engine: "python" | "ts"): Approval | null {
  const file = path.join(root, APPROVAL_FILE);
  const stat = fs.lstatSync(file, { throwIfNoEntry: false });
  if (!stat) return null;
  if (!stat.isFile()) throw new Error(`${APPROVAL_FILE} must be a regular file.`);
  const parsed = parseRecord(file);
  const table = parsed[engine];
  if (table === undefined) return null;
  if (
    !isRecord(table) ||
    Object.keys(table).length !== 2 ||
    typeof table["digest"] !== "string" ||
    !/^sha256:[0-9a-f]{64}$/.test(table["digest"]) ||
    !sortedPaths(table["paths"])
  ) {
    throw new Error(
      `Malformed [${engine}] table in ${APPROVAL_FILE}. Expected a SHA-256 digest and strictly sorted paths without ASCII control characters.`,
    );
  }
  return { digest: table["digest"], paths: table["paths"] };
}

function renderTable(name: string, record: Approval) {
  return [
    `[${name}]`,
    `digest = "${record.digest}"`,
    "paths = [",
    ...record.paths.map((file) => `    ${JSON.stringify(file)},`),
    "]",
  ].join("\n");
}

export function writeApproval(root: string, record: Approval) {
  const python = readApproval(root, "python");
  const sections = [HEADER];
  if (python) sections.push(renderTable("python", python));
  sections.push(renderTable("ts", record));
  const file = path.join(root, APPROVAL_FILE);
  const text = sections.join("\n\n") + "\n";
  replaceFile(file, text);
}
