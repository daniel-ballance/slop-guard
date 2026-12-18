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

function comparePaths(left: string, right: string) {
  return Buffer.compare(Buffer.from(left), Buffer.from(right));
}

export function validateApprovalPath(file: string) {
  if (/[\t\n]/.test(file))
    throw new Error("Protected paths cannot contain tabs or newlines: " + JSON.stringify(file));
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

export function matchesApproval(record: Approval, expected: Approval): boolean {
  return (
    record.digest === expected.digest &&
    record.paths.length === expected.paths.length &&
    record.paths.every((file, index) => file === expected.paths[index])
  );
}

function sortedPaths(value: unknown): value is string[] {
  if (!Array.isArray(value) || !value.every((item) => typeof item === "string")) return false;
  return value.every((file, i) => !i || comparePaths(value[i - 1] ?? "", file) < 0);
}

export function readApproval(root: string, engine: "python" | "ts"): Approval | null {
  const file = path.join(root, APPROVAL_FILE);
  const stat = fs.lstatSync(file, { throwIfNoEntry: false });
  if (!stat) return null;
  if (!stat.isFile()) throw new Error(`${APPROVAL_FILE} must be a regular file.`);
  const text = new TextDecoder("utf-8", { fatal: true }).decode(fs.readFileSync(file));
  const table = parseToml(text)[engine];
  if (table === undefined) return null;
  if (
    !isRecord(table) ||
    Object.keys(table).length !== 2 ||
    typeof table["digest"] !== "string" ||
    !/^sha256:[0-9a-f]{64}$/.test(table["digest"]) ||
    !sortedPaths(table["paths"])
  ) {
    throw new Error(
      `Malformed [${engine}] table in ${APPROVAL_FILE}. Expected a SHA-256 digest and sorted paths.`,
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
  if (fs.existsSync(file)) replaceFile(file, text);
  else fs.writeFileSync(file, text, { flag: "wx" });
}
