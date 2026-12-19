import fs from "node:fs";
import { XMLParser, XMLValidator } from "fast-xml-parser";
import {
  attribute,
  checkOutcome,
  validateIdentity,
  junitError,
  nodeSummary,
  type ReportContext,
  type TestInventory,
} from "./gates-junit-identity.ts";
import { type Finding } from "./findings.ts";
import { isRecord } from "./syntax.ts";

export interface JunitSummary {
  readonly totalCases: number;
  readonly skippedCases: number;
  readonly failedCases: number;
  readonly errorCases: number;
  readonly executedCases: number;
}

const EMPTY_JUNIT: JunitSummary = {
  totalCases: 0,
  skippedCases: 0,
  failedCases: 0,
  errorCases: 0,
  executedCases: 0,
};

const SKIPPED_STATUSES = new Set(["skipped", "notrun", "disabled", "ignored", "todo", "pending"]);
const FAILED_STATUSES = new Set(["failed", "failure"]);
const ERROR_STATUSES = new Set(["error", "errored", "cancelled", "canceled"]);
const FAILURE_TAGS = new Set(["failure", "flakyfailure", "rerunfailure"]);
const ERROR_TAGS = new Set(["error", "flakyerror", "rerunerror", "cancelled", "canceled"]);

function toArray(value: unknown): readonly unknown[] {
  if (value === undefined || value === null) {
    return [];
  }
  return Array.isArray(value) ? value : [value];
}

function localTagName(rawKey: string): string {
  const colonIdx = rawKey.lastIndexOf(":");
  return (colonIdx >= 0 ? rawKey.slice(colonIdx + 1) : rawKey).toLowerCase();
}

function collectMatchingChildren(
  node: Record<string, unknown>,
  targetLocal: string,
): readonly unknown[] {
  const out: unknown[] = [];
  for (const [key, val] of Object.entries(node)) {
    if (!key.startsWith("@_") && localTagName(key) === targetLocal) {
      out.push(...toArray(val));
    }
  }
  return out;
}

function parseStrictAttrInt(
  node: Record<string, unknown>,
  attrName: string,
  xmlPath: string,
  findings: Finding[],
): number | null {
  const value = node[attrName];
  if (value === undefined || value === null) {
    return null;
  }
  if (typeof value === "string" && /^\d+$/.test(value.trim())) {
    return Number.parseInt(value.trim(), 10);
  }
  findings.push(
    junitError(
      xmlPath,
      `Invalid non-integer JUnit attribute ${attrName}=${JSON.stringify(value)}.`,
    ),
  );
  return null;
}

interface SubtreeCounts {
  totalCases: number;
  skippedCases: number;
  failedCases: number;
  errorCases: number;
}

function classifyTestCase(tc: Record<string, unknown>): {
  readonly skipped: boolean;
  readonly failed: boolean;
  readonly errored: boolean;
} {
  let skipped = false;
  let failed = false;
  let errored = false;
  for (const key of Object.keys(tc)) {
    if (key.startsWith("@_") || key === "#text") {
      continue;
    }
    const local = localTagName(key);
    if (local === "skipped") {
      skipped = true;
    } else if (FAILURE_TAGS.has(local)) {
      failed = true;
    } else if (ERROR_TAGS.has(local)) {
      errored = true;
    }
  }
  const rawStatus = tc["@_status"];
  if (typeof rawStatus === "string") {
    const status = rawStatus.trim().toLowerCase();
    if (SKIPPED_STATUSES.has(status)) {
      skipped = true;
    } else if (FAILED_STATUSES.has(status)) {
      failed = true;
    } else if (ERROR_STATUSES.has(status)) {
      errored = true;
    }
  }
  return { skipped, failed, errored };
}

function tallyDirectTestCases(
  suite: Record<string, unknown>,
  ancestry: readonly string[],
  ctx: ReportContext,
): SubtreeCounts {
  const counts: SubtreeCounts = { totalCases: 0, skippedCases: 0, failedCases: 0, errorCases: 0 };
  const { xmlPath, findings } = ctx;
  const rawCases = collectMatchingChildren(suite, "testcase");

  for (const tc of rawCases) {
    counts.totalCases += 1;
    if (!isRecord(tc)) {
      findings.push(
        junitError(xmlPath, "JUnit <testcase> is missing a non-empty `name` attribute."),
      );
      continue;
    }
    validateIdentity(tc, ancestry, ctx);
    checkOutcome(tc, false, ctx);
    const state = classifyTestCase(tc);
    if (state.skipped) {
      counts.skippedCases += 1;
    }
    if (state.failed) {
      counts.failedCases += 1;
    }
    if (state.errored) {
      counts.errorCases += 1;
    }
  }
  return counts;
}

function checkDeclaredHeaderCounts(
  node: Record<string, unknown>,
  actual: SubtreeCounts,
  tagLabel: string,
  ctx: ReportContext,
): void {
  const { xmlPath, findings } = ctx;
  const pytest = !ctx.node && tagLabel === "testsuite" && attribute(node, "name") === "pytest";
  const pairs: readonly [string, number, boolean][] = [
    ["@_tests", actual.totalCases, false],
    ["@_disabled", 0, true],
    ["@_skipped", actual.skippedCases, true],
    ["@_failures", actual.failedCases, true],
    ["@_errors", actual.errorCases, true],
  ];
  for (const [attr, actualVal, forbidPositive] of pairs) {
    const declared = parseStrictAttrInt(node, attr, xmlPath, findings);
    if (declared === null) {
      continue;
    }
    if (pytest && attr === "@_tests" && actualVal > 0 && declared > actualVal) continue;
    if (declared !== actualVal) {
      findings.push(
        junitError(
          xmlPath,
          `JUnit <${tagLabel}> declared ${attr.slice(2)}=${String(declared)} but subtree contains ${String(actualVal)}.`,
        ),
      );
    } else if (forbidPositive && declared > 0) {
      findings.push(
        junitError(
          xmlPath,
          `JUnit <${tagLabel}> declared non-zero ${attr.slice(2)}=${String(declared)}.`,
        ),
      );
    }
  }
}

function evaluateSuiteNode(
  node: Record<string, unknown>,
  tagLabel: string,
  parents: readonly string[],
  ctx: ReportContext,
): SubtreeCounts {
  checkOutcome(node, true, ctx);
  const ancestry = [...parents, attribute(node, "name")];
  const totals = tallyDirectTestCases(node, ancestry, ctx);
  let direct = totals.totalCases;
  for (const tag of ["testsuite", "testsuites"]) {
    for (const child of collectMatchingChildren(node, tag)) {
      direct++;
      if (!isRecord(child)) continue;
      if (tag === "testsuite") ctx.totalSuites++;
      const sub = evaluateSuiteNode(child, tag, ancestry, ctx);
      totals.totalCases += sub.totalCases;
      totals.skippedCases += sub.skippedCases;
      totals.failedCases += sub.failedCases;
      totals.errorCases += sub.errorCases;
    }
  }
  const header = ctx.node && tagLabel === "testsuite" ? { ...totals, totalCases: direct } : totals;
  checkDeclaredHeaderCounts(node, header, tagLabel, ctx);
  return totals;
}

function validateSummaryFloors(
  summary: JunitSummary,
  xmlPath: string,
  minTests: number,
  findings: Finding[],
): void {
  if (summary.totalCases === 0) {
    findings.push(junitError(xmlPath, "JUnit XML contains zero <testcase> elements."));
  }
  if (summary.skippedCases > 0) {
    findings.push(
      junitError(
        xmlPath,
        `JUnit XML contains ${String(summary.skippedCases)} skipped testcase(s); zero skips allowed.`,
      ),
    );
  }
  if (summary.failedCases > 0 || summary.errorCases > 0) {
    findings.push(
      junitError(
        xmlPath,
        `JUnit XML reports ${String(summary.failedCases)} failure(s) and ${String(summary.errorCases)} error(s).`,
      ),
    );
  }
  if (summary.executedCases < minTests) {
    findings.push(
      junitError(
        xmlPath,
        `Executed test count ${String(summary.executedCases)} is below required floor ${String(minTests)}.`,
      ),
    );
  }
}

/**
 * Structurally parse and validate JUnit XML (entities disabled), reconciling counts recursively.
 */
export function evaluateJunitXml(
  xmlPath: string,
  minTests: number,
  inventory?: TestInventory,
  names: string[] = [],
): { readonly summary: JunitSummary; readonly findings: readonly Finding[] } {
  if (!fs.existsSync(xmlPath)) {
    return {
      summary: EMPTY_JUNIT,
      findings: [junitError(xmlPath, `JUnit XML file not found: '${xmlPath}'.`)],
    };
  }
  const rawXml = fs.readFileSync(xmlPath, "utf8");
  if (/<!(?:DOCTYPE|ENTITY)\b/i.test(rawXml)) {
    return {
      summary: EMPTY_JUNIT,
      findings: [junitError(xmlPath, "JUnit XML contains forbidden DOCTYPE/ENTITY declaration.")],
    };
  }
  const validation = XMLValidator.validate(rawXml);
  if (validation !== true) {
    return {
      summary: EMPTY_JUNIT,
      findings: [junitError(xmlPath, `Malformed JUnit XML: ${validation.err.msg}`)],
    };
  }
  const parser = new XMLParser({
    ignoreAttributes: false,
    commentPropName: "#comment",
    attributeNamePrefix: "@_",
    processEntities: false,
    htmlEntities: false,
    parseAttributeValue: false,
  });
  const parsed: unknown = parser.parse(rawXml);
  if (!isRecord(parsed)) {
    return {
      summary: EMPTY_JUNIT,
      findings: [junitError(xmlPath, "Malformed JUnit XML root element.")],
    };
  }
  return evaluateRoot(parsed, xmlPath, minTests, inventory, names);
}
function evaluateRoot(
  parsed: Record<string, unknown>,
  xmlPath: string,
  minTests: number,
  inventory: TestInventory | undefined,
  names: string[],
) {
  const findings: Finding[] = [];
  const roots = Object.keys(parsed).filter((k) => !k.startsWith("?") && k !== "#comment");
  const tag = roots[0] ?? "";
  const root = parsed[tag];
  if (
    roots.length !== 1 ||
    !["testsuite", "testsuites"].includes(localTagName(tag)) ||
    !isRecord(root)
  ) {
    return {
      summary: EMPTY_JUNIT,
      findings: [junitError(xmlPath, "Expected a single JUnit suite root.")],
    };
  }
  const node = nodeSummary(toArray(root["#comment"]), xmlPath, findings);
  const ctx: ReportContext = {
    totalSuites: 0,
    names,
    xmlPath,
    findings,
    inventory,
    node: node !== undefined,
    identities: new Set(),
  };
  const totals = evaluateSuiteNode(root, localTagName(tag), [], ctx);
  node?.(totals.totalCases, ctx.totalSuites);
  const summary: JunitSummary = {
    ...totals,
    executedCases: Math.max(0, totals.totalCases - totals.skippedCases),
  };
  validateSummaryFloors(summary, xmlPath, minTests, findings);
  return { summary, findings };
}
