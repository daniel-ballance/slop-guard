import path from "node:path";
import { createFinding, type Finding } from "./findings.ts";

export interface TestInventory {
  readonly root: string;
  readonly tests: ReadonlySet<string>;
}
export interface ReportContext {
  readonly xmlPath: string;
  readonly findings: Finding[];
  readonly inventory: TestInventory | undefined;
  readonly node: boolean;
  totalSuites: number;
  readonly names: string[];
  readonly identities: Set<string>;
}

export function junitError(xmlPath: string, message: string): Finding {
  return createFinding({
    rule: "junit-gate-failed",
    path: xmlPath,
    line: 1,
    blocking: true,
    message,
  });
}

function decodeReference(ref: string, number: string): string {
  const code = number.startsWith("x") ? Number.parseInt(number.slice(1), 16) : Number(number);
  return code <= 0x10ffff ? String.fromCodePoint(code) : ref;
}
export function attribute(node: Record<string, unknown>, key: string): string {
  const value = node["@_" + key];
  return typeof value === "string"
    ? value
        .replace(/&#(x[\da-fA-F]+|\d+);/g, decodeReference)
        .replaceAll("&lt;", "<")
        .replaceAll("&gt;", ">")
        .replaceAll("&quot;", '"')
        .replaceAll("&apos;", "'")
        .replaceAll("&amp;", "&")
        .trim()
    : "";
}

export function validateIdentity(
  tc: Record<string, unknown>,
  suite: readonly string[],
  ctx: ReportContext,
) {
  const { xmlPath, findings, inventory, identities } = ctx;
  const name = attribute(tc, "name");
  ctx.names.push(name);
  const cls = attribute(tc, "classname");
  const file = attribute(tc, "file").replaceAll("\\", "/");
  const canonical = file ? path.resolve(inventory?.root ?? ".", file) : "";
  if (!name) findings.push(junitError(xmlPath, "JUnit <testcase> is missing a non-empty name."));
  if (inventory && Object.hasOwn(tc, "@_file") && !inventory.tests.has(canonical)) {
    findings.push(
      junitError(xmlPath, "JUnit file is outside the discovered test inventory: " + file),
    );
  }
  if (
    cls === "test" &&
    (canonical === name || canonical.endsWith("/" + name.replace(/^\.\//, "")))
  ) {
    findings.push(junitError(xmlPath, "File placeholder is not an executed test: " + name));
  }
  const id = JSON.stringify([canonical, suite, cls, name]);
  if (identities.has(id))
    findings.push(junitError(xmlPath, "Duplicate JUnit <testcase> identity " + id));
  identities.add(id);
}

const PASS = new Set(["pass", "passed", "success", "successful", "run", "ok", "completed"]);
const METADATA = new Set([
  "system-out",
  "system-err",
  "properties",
  "property",
  "#text",
  "#comment",
]);
export function checkOutcome(node: Record<string, unknown>, suite: boolean, ctx: ReportContext) {
  for (const key of Object.keys(node)) {
    const local = key.slice(key.lastIndexOf(":") + 1).toLowerCase();
    if (key.startsWith("@_")) {
      const value = attribute(node, key.slice(2)).toLowerCase();
      if (/^(?:@_)?(?:status|result|outcome)$/.test(local) && !PASS.has(value))
        ctx.findings.push(junitError(ctx.xmlPath, "Nonpassing JUnit status: " + value));
      if (
        /^(?:@_)?(?:exit[_-]?(?:code|status)|disabled|skipped|todo|pending|cancelled|canceled|failed|error)$/.test(
          local,
        ) &&
        !/^(?:0+|false)$/.test(value)
      )
        ctx.findings.push(junitError(ctx.xmlPath, "Nonpassing JUnit attribute: " + key));
    } else if (
      !METADATA.has(local) &&
      !(suite && ["testcase", "testsuite", "testsuites"].includes(local))
    ) {
      ctx.findings.push(
        junitError(
          ctx.xmlPath,
          "Unexpected or nonpassing JUnit element: " +
            local +
            (suite ? "" : " in " + attribute(node, "name")),
        ),
      );
    }
  }
}

export function nodeSummary(comments: readonly unknown[], xmlPath: string, findings: Finding[]) {
  const counts = new Map<string, number>();
  for (const comment of comments) {
    if (typeof comment !== "string") continue;
    const match =
      /^\s*(tests|suites|pass|fail|cancelled|skipped|todo|exit[_ -]?(?:code|status))\s*[:=]?\s*(-?\d+)\s*$/i.exec(
        comment,
      );
    if (!match?.[1]) continue;
    const key = match[1].toLowerCase();
    const value = Number(match[2]);
    if (
      counts.has(key) ||
      !Number.isSafeInteger(value) ||
      value < 0 ||
      (!["tests", "suites", "pass"].includes(key) && value !== 0)
    )
      findings.push(junitError(xmlPath, "Runner reported " + comment.trim()));
    counts.set(key, value);
  }
  const tests = counts.get("tests");
  const pass = counts.get("pass");
  if (tests !== pass) findings.push(junitError(xmlPath, "Node pass count must equal tests."));
  const suites = counts.get("suites");
  if (!["tests", "suites"].some((k) => counts.has(k))) return undefined;
  return (cases: number, actualSuites: number) => {
    if (
      tests === undefined ||
      tests < cases ||
      (suites === undefined
        ? tests !== cases
        : suites > actualSuites || tests + suites !== cases + actualSuites)
    )
      findings.push(junitError(xmlPath, "Node summary disagrees with counted cases and suites."));
  };
}
