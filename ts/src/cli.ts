#!/usr/bin/env node
/**
 * Command-line interface for slop-guard-ts (`init`, `check`, `explain`, `doctor`).
 */

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";
import semver from "semver";
import { loadConfig, type SlopGuardConfig } from "./config.ts";
import { runDoctor } from "./doctor.ts";
import { discoverFilesOnDisk } from "./files.ts";
import {
  createFinding,
  findingToDict,
  formatFinding,
  RULE_CATALOG,
  type Finding,
} from "./findings.ts";
import { evaluateJunitXml, evaluateStrykerReport } from "./gates.ts";
import { GitTrustError } from "./git.ts";
import { applyInit } from "./init.ts";
import { checkResultToPayload, evaluateCheck, type CheckResult } from "./ratchet.ts";

export const VERSION = "0.1.0";

function checkRequiredVersion(required: string | null): Finding | null {
  if (required === null) {
    return null;
  }
  const range = /[<>=!~^]/.test(required) ? required : `>=${required}`;
  if (!semver.satisfies(VERSION, range, { includePrerelease: true })) {
    return createFinding({
      rule: "engine-version-mismatch",
      path: "slop-guard.toml",
      line: 1,
      blocking: true,
      message: `Active slop-guard-ts ${VERSION} does not satisfy policy requirement '${required}'.`,
    });
  }
  return null;
}

interface GateArgs {
  readonly junit: string | undefined;
  readonly minTestsRaw: string;
  readonly strykerReport: string | undefined;
  readonly strykerMinScoreRaw: string;
}

function runOptionalGates(
  targetRoot: string,
  config: SlopGuardConfig,
  gateArgs: GateArgs,
): { readonly gatePayload: Record<string, unknown>; readonly findings: readonly Finding[] } {
  const gatePayload: Record<string, unknown> = {};
  const findings: Finding[] = [];

  if (gateArgs.junit !== undefined) {
    const trimmedMin = gateArgs.minTestsRaw.trim();
    if (!/^\d+$/.test(trimmedMin)) {
      throw new Error(`Invalid --min-tests value: ${gateArgs.minTestsRaw}`);
    }
    const minTests = Number.parseInt(trimmedMin, 10);
    if (!Number.isSafeInteger(minTests) || minTests < 1) {
      throw new Error(`Invalid --min-tests value: ${gateArgs.minTestsRaw}`);
    }
    const junitGate = evaluateJunitXml(path.resolve(targetRoot, gateArgs.junit), minTests);
    gatePayload["junit"] = junitGate.summary;
    findings.push(...junitGate.findings);
  }

  if (gateArgs.strykerReport !== undefined) {
    const trimmedScore = gateArgs.strykerMinScoreRaw.trim();
    if (!/^\d+(?:\.\d+)?$/.test(trimmedScore)) {
      throw new Error(`Invalid --stryker-min-score value: ${gateArgs.strykerMinScoreRaw}`);
    }
    const minScore = Number.parseFloat(trimmedScore);
    if (!Number.isFinite(minScore) || minScore <= 0 || minScore > 1) {
      throw new Error(`Invalid --stryker-min-score value: ${gateArgs.strykerMinScoreRaw}`);
    }
    const discovered = discoverFilesOnDisk(targetRoot, config);
    const strykerGate = evaluateStrykerReport(
      path.resolve(targetRoot, gateArgs.strykerReport),
      minScore,
      config,
      discovered.sourceTsFiles,
      targetRoot,
    );
    gatePayload["stryker"] = strykerGate.summary;
    findings.push(...strykerGate.findings);
  }
  return { gatePayload, findings };
}

function renderCheckOutput(
  result: CheckResult,
  allViolations: readonly Finding[],
  gatePayload: Record<string, unknown>,
  asJson: boolean,
): void {
  if (asJson) {
    const payload = {
      ...checkResultToPayload(result),
      ok: allViolations.length === 0,
      violation_count: allViolations.length,
      violations: allViolations.map((item) => findingToDict(item)),
      ...(Object.keys(gatePayload).length > 0 ? { gates: gatePayload } : {}),
    };
    console.log(JSON.stringify(payload, null, 2));
    return;
  }
  if (allViolations.length > 0) {
    for (const item of allViolations) {
      console.log(formatFinding(item));
    }
    console.log(`\nslop-guard-ts failed with ${String(allViolations.length)} violation(s).`);
    return;
  }
  const suffix =
    result.baseSha !== null
      ? ` (${String(result.grandfatheredCount)} grandfathered, ${String(result.resolvedCount)} resolved vs ${result.baseSha.slice(0, 8)})`
      : "";
  console.log(`slop-guard-ts passed: 0 violations${suffix}.`);
  if (result.unsupportedFiles.length > 0) {
    console.log(
      `warning: ${String(result.unsupportedFiles.length)} unsupported source file(s) not scanned (run \`slop-guard-ts doctor\` for list).`,
    );
  }
}

function runCheckCommand(argv: readonly string[]): number {
  const { values, positionals } = parseArgs({
    args: [...argv],
    allowPositionals: true,
    options: {
      base: { type: "string" },
      "policy-ref": { type: "string" },
      junit: { type: "string" },
      "min-tests": { type: "string", default: "1" },
      "stryker-report": { type: "string" },
      "stryker-min-score": { type: "string", default: "0.80" },
      "protect-configs": { type: "boolean", default: false },
      "allow-config-changes": { type: "boolean", default: false },
      json: { type: "boolean", default: false },
    },
  });

  const targetRoot = path.resolve(positionals[0] ?? ".");
  const config = loadConfig(targetRoot, values["policy-ref"]);
  const versionErr = checkRequiredVersion(config.requiredVersion);
  const result = evaluateCheck(targetRoot, config, {
    baseRef: values.base ?? null,
    protectConfigs: values["protect-configs"],
    allowConfigChanges: values["allow-config-changes"],
  });
  const gates = runOptionalGates(targetRoot, config, {
    junit: values.junit,
    minTestsRaw: values["min-tests"],
    strykerReport: values["stryker-report"],
    strykerMinScoreRaw: values["stryker-min-score"],
  });

  const allViolations = [
    ...(versionErr !== null ? [versionErr] : []),
    ...gates.findings,
    ...result.violations,
  ];
  renderCheckOutput(result, allViolations, gates.gatePayload, values.json);
  return allViolations.length === 0 ? 0 : 1;
}

function runInitCommand(argv: readonly string[]): number {
  const { values, positionals } = parseArgs({
    args: [...argv],
    allowPositionals: true,
    options: {
      "dry-run": { type: "boolean", default: false },
      github: { type: "boolean", default: false },
      react: { type: "boolean" },
      "node-version": { type: "string", default: "26" },
      json: { type: "boolean", default: false },
    },
  });
  const actions = applyInit(path.resolve(positionals[0] ?? "."), {
    dryRun: values["dry-run"],
    includeGithub: values.github,
    nodeVersion: values["node-version"],
    ...(values.react !== undefined ? { enableReact: values.react } : {}),
  });
  if (values.json) {
    console.log(
      JSON.stringify(
        {
          dry_run: values["dry-run"],
          actions: actions.map((a) => ({ path: a.relPath, kind: a.kind })),
        },
        null,
        2,
      ),
    );
    return 0;
  }
  if (actions.length === 0) {
    console.log("slop-guard-ts init: repository is already configured (no changes needed).");
    return 0;
  }
  const prefix = values["dry-run"] ? "[dry-run] " : "";
  for (const action of actions) {
    console.log(`${prefix}${action.kind}: ${action.relPath}`);
  }
  return 0;
}

function runExplainCommand(argv: readonly string[]): number {
  const { values, positionals } = parseArgs({
    args: [...argv],
    allowPositionals: true,
    options: { json: { type: "boolean", default: false } },
  });
  const rule = positionals[0];
  if (rule === undefined) {
    const sorted = Object.entries(RULE_CATALOG).toSorted(([a], [b]) => a.localeCompare(b));
    if (values.json) {
      console.log(
        JSON.stringify(Object.fromEntries(sorted.map(([k, v]) => [k, v.summary])), null, 2),
      );
    } else {
      for (const [ruleId, doc] of sorted) {
        console.log(
          `${ruleId.padEnd(36)} [${doc.grandfatherable ? "ratcheted" : "blocking"}] ${doc.summary}`,
        );
      }
    }
    return 0;
  }
  const doc = RULE_CATALOG[rule];
  if (doc === undefined) {
    console.error(`Unknown rule: '${rule}'. Run \`slop-guard-ts explain\` to list rules.`);
    return 2;
  }
  if (values.json) {
    console.log(JSON.stringify(doc, null, 2));
  } else {
    console.log(`[${doc.rule}] ${doc.summary}\n`);
    console.log(`Why: ${doc.why}`);
    console.log(`Fix: ${doc.fix}`);
    console.log(`Grandfatherable in --base ratchet: ${doc.grandfatherable ? "yes" : "no"}`);
  }
  return 0;
}

function runDoctorCommand(argv: readonly string[]): number {
  const { values, positionals } = parseArgs({
    args: [...argv],
    allowPositionals: true,
    options: { json: { type: "boolean", default: false } },
  });
  const report = runDoctor(path.resolve(positionals[0] ?? "."));
  if (values.json) {
    console.log(JSON.stringify(report, null, 2));
    return 0;
  }
  console.log(`slop-guard-ts ${VERSION} (Node ${report.nodeVersion})`);
  console.log(`repo:         ${report.repoRoot} (git=${String(report.isGitRepo)})`);
  console.log(`lockfile:     ${report.lockfileKind}`);
  console.log(`workspaces:   ${report.workspaceMembers.join(", ") || "<single-package>"}`);
  console.log(`source_roots: ${report.sourceRoots.join(", ") || "<none>"}`);
  console.log(`test_roots:   ${report.testRoots.join(", ") || "<none>"}`);
  console.log(
    `react:        enabled=${String(report.reactEnabled)} detected=${String(report.reactDetected)} (compiler=${String(report.reactCompilerEnabled)})`,
  );
  console.log(
    `files:        ts=${String(report.discoveredCounts.tsFiles)} js=${String(report.discoveredCounts.jsFiles)} tests=${String(report.discoveredCounts.testFiles)} unsupported=${String(report.discoveredCounts.unsupportedFiles)}`,
  );
  if (report.unsupportedFiles.length > 0) {
    console.log(`uncovered:    ${report.unsupportedFiles.slice(0, 10).join(", ")}`);
  }
  for (const [role, paths] of Object.entries(report.optionalRoles)) {
    console.log(`${role.padEnd(14)}${paths.join(", ") || "<disabled>"}`);
  }
  console.log(`waivers:      ${String(report.waiverCount)}`);
  const present = Object.entries(report.availableTools)
    .filter(([, loc]) => loc !== null)
    .map(([name]) => name);
  console.log(`tools found:  ${present.join(", ")}`);
  return 0;
}

const SUBCOMMANDS: Readonly<Record<string, (argv: readonly string[]) => number>> = {
  check: runCheckCommand,
  init: runInitCommand,
  explain: runExplainCommand,
  doctor: runDoctorCommand,
};

/**
 * Main CLI entrypoint returning process exit code (0 pass, 1 violations, 2 CLI/config/git error).
 */
export function main(argv: readonly string[] = process.argv.slice(2)): number {
  const first = argv[0];
  if (first === "--version" || first === "-V") {
    console.log(`slop-guard-ts ${VERSION}`);
    return 0;
  }
  if (first === undefined || first === "--help" || first === "-h") {
    console.log("Usage: slop-guard-ts <check|init|explain|doctor> [options]");
    return first === undefined ? 2 : 0;
  }
  const handler = SUBCOMMANDS[first];
  if (handler === undefined) {
    console.error(`Unknown command: '${first}'. Expected check, init, explain, or doctor.`);
    return 2;
  }
  try {
    return handler(argv.slice(1));
  } catch (error: unknown) {
    const prefix = error instanceof GitTrustError ? "git trust error" : "error";
    const msg = error instanceof Error ? error.message : String(error);
    console.error(`slop-guard-ts ${prefix}: ${msg}`);
    return 2;
  }
}

function isDirectCliInvocation(): boolean {
  const entry = process.argv[1];
  if (entry === undefined || entry.length === 0) {
    return false;
  }
  try {
    return fs.realpathSync(entry) === fs.realpathSync(fileURLToPath(import.meta.url));
  } catch {
    return false;
  }
}

if (isDirectCliInvocation()) {
  process.exitCode = main();
}
