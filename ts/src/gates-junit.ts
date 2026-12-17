/**
 * Structural JUnit XML test gate (strict XML validation, entities disabled, recursive count reconciliation).
 */

import fs from "node:fs";
import { XMLParser, XMLValidator } from "fast-xml-parser";
import { createFinding, type Finding } from "./findings.ts";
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
  if (typeof value === "number" && Number.isInteger(value) && value >= 0) {
    return value;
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

function junitError(xmlPath: string, message: string): Finding {
  return createFinding({
    rule: "junit-gate-failed",
    path: xmlPath,
    line: 1,
    blocking: true,
    message,
  });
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
  xmlPath: string,
  findings: Finding[],
): SubtreeCounts {
  const counts: SubtreeCounts = { totalCases: 0, skippedCases: 0, failedCases: 0, errorCases: 0 };
  const seenIds = new Set<string>();
  const rawCases = collectMatchingChildren(suite, "testcase");

  for (const tc of rawCases) {
    counts.totalCases += 1;
    if (!isRecord(tc)) {
      findings.push(
        junitError(xmlPath, "JUnit <testcase> is missing a non-empty `name` attribute."),
      );
      continue;
    }
    const tcName = typeof tc["@_name"] === "string" ? tc["@_name"].trim() : "";
    const tcClass = typeof tc["@_classname"] === "string" ? tc["@_classname"].trim() : "";
    const tcFile = typeof tc["@_file"] === "string" ? tc["@_file"].trim() : "";
    if (tcName.length === 0) {
      findings.push(
        junitError(xmlPath, "JUnit <testcase> is missing a non-empty `name` attribute."),
      );
    } else {
      const id = tcFile.length > 0 ? `${tcFile}::${tcClass}::${tcName}` : `${tcClass}::${tcName}`;
      if (seenIds.has(id)) {
        findings.push(
          junitError(xmlPath, `Duplicate JUnit <testcase> identity '${id}' within the same suite.`),
        );
      }
      seenIds.add(id);
    }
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
  xmlPath: string,
  findings: Finding[],
): void {
  const pairs: readonly [string, number, boolean][] = [
    ["@_tests", actual.totalCases, false],
    ["@_skipped", actual.skippedCases, true],
    ["@_failures", actual.failedCases, true],
    ["@_errors", actual.errorCases, true],
  ];
  for (const [attr, actualVal, forbidPositive] of pairs) {
    const declared = parseStrictAttrInt(node, attr, xmlPath, findings);
    if (declared === null) {
      continue;
    }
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
  const declaredDisabled = parseStrictAttrInt(node, "@_disabled", xmlPath, findings);
  if (declaredDisabled !== null && declaredDisabled > 0) {
    findings.push(
      junitError(
        xmlPath,
        `JUnit <${tagLabel}> declared non-zero disabled=${String(declaredDisabled)}.`,
      ),
    );
  }
}

function evaluateSuiteNode(
  node: Record<string, unknown>,
  tagLabel: string,
  xmlPath: string,
  findings: Finding[],
): SubtreeCounts {
  const totals = tallyDirectTestCases(node, xmlPath, findings);
  for (const key of Object.keys(node)) {
    if (key.startsWith("@_")) {
      continue;
    }
    const local = localTagName(key);
    if (ERROR_TAGS.has(local)) {
      totals.errorCases += toArray(node[key]).length;
    } else if (FAILURE_TAGS.has(local)) {
      totals.failedCases += toArray(node[key]).length;
    }
  }
  for (const childSuite of collectMatchingChildren(node, "testsuite")) {
    if (isRecord(childSuite)) {
      const sub = evaluateSuiteNode(childSuite, "testsuite", xmlPath, findings);
      totals.totalCases += sub.totalCases;
      totals.skippedCases += sub.skippedCases;
      totals.failedCases += sub.failedCases;
      totals.errorCases += sub.errorCases;
    }
  }
  for (const childGroup of collectMatchingChildren(node, "testsuites")) {
    if (isRecord(childGroup)) {
      const sub = evaluateSuiteNode(childGroup, "testsuites", xmlPath, findings);
      totals.totalCases += sub.totalCases;
      totals.skippedCases += sub.skippedCases;
      totals.failedCases += sub.failedCases;
      totals.errorCases += sub.errorCases;
    }
  }
  checkDeclaredHeaderCounts(node, totals, tagLabel, xmlPath, findings);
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
  const findings: Finding[] = [];
  const totals = evaluateSuiteNode(parsed, "root", xmlPath, findings);
  const summary: JunitSummary = {
    ...totals,
    executedCases: Math.max(0, totals.totalCases - totals.skippedCases),
  };
  validateSummaryFloors(summary, xmlPath, minTests, findings);
  return { summary, findings };
}
