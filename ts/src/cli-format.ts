/**
 * Human-readable text renderers for `slop-guard-ts check` and `slop-guard-ts doctor`.
 */

import { getGitPrefix } from "./git.ts";
import type { DoctorReport } from "./doctor.ts";
import { displayWidth, findingToDict, formatFinding, type Finding } from "./findings.ts";
import { checkResultToPayload, type CheckResult } from "./ratchet.ts";

/**
 * Render `check` output in JSON or concise text mode (with fail-closed bootstrap guidance).
 */
export function renderCheckOutput(
  result: CheckResult,
  allViolations: readonly Finding[],
  gatePayload: Record<string, unknown>,
  asJson: boolean,
  root: string,
): void {
  if (asJson) {
    const payload = {
      ...checkResultToPayload(result),
      schema_version: 1,
      engine: "ts",
      project: result.baseSha ? getGitPrefix(root) : ".",
      ok: allViolations.length === 0,
      violation_count: allViolations.length,
      violations: allViolations.map((item) => findingToDict(item)),
      ...(Object.keys(gatePayload).length > 0 ? { gates: gatePayload } : {}),
    };
    console.log(JSON.stringify(payload, null, 2));
    return;
  }
  if (result.policyWeakenings.length > 0) {
    const baseTag = result.baseSha !== null ? ` vs ${result.baseSha.slice(0, 8)}` : "";
    console.log(`Notice  Policy weakened${baseTag} (review in PR):`);
    for (const item of result.policyWeakenings) console.log(`  - ${item}`);
  }
  if (Object.keys(gatePayload).length)
    console.log("Gates evaluated  " + Object.keys(gatePayload).join(", "));
  if (allViolations.length > 0) {
    if (result.baseSha)
      console.log(
        "Policy " +
          result.policySource +
          " · base " +
          result.baseSha.slice(0, 10) +
          " · " +
          String(result.grandfatheredCount) +
          " grandfathered",
      );
    printFindings(allViolations);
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

/**
 * Render `doctor` output in concise human-readable text format.
 */
export function renderDoctorText(report: DoctorReport, version: string): void {
  console.log(`slop-guard-ts ${version} (Node ${report.nodeVersion})`);
  console.log(`repo:            ${report.repoRoot} (git=${String(report.isGitRepo)})`);
  if (report.ancestorPolicyRoot !== null) {
    console.log(`policy_root:     ${report.ancestorPolicyRoot} (ancestor workspace/policy root)`);
  }
  console.log(`lockfile:        ${report.lockfileKind}`);
  console.log(`workspaces:      ${report.workspaceMembers.join(", ") || "<single-package>"}`);
  console.log(`source_roots:    ${report.sourceRoots.join(", ") || "<none>"}`);
  console.log(`test_roots:      ${report.testRoots.join(", ") || "<none>"}`);
  console.log(
    `react:           enabled=${String(report.reactEnabled)} detected=${String(report.reactDetected)} (compiler=${String(report.reactCompilerEnabled)})`,
  );
  const counts = report.discoveredCounts;
  const jsSummary =
    counts.allowedJsFiles > 0
      ? `js=${String(counts.jsFiles)}(allowed=${String(counts.allowedJsFiles)})`
      : `js=${String(counts.jsFiles)}`;
  console.log(
    `files:           ts=${String(counts.tsFiles)} ${jsSummary} tests=${String(counts.testFiles)} unsupported=${String(counts.unsupportedFiles)} unscanned=${String(counts.unscannedCodeFiles)}`,
  );
  renderDoctorDiagnostics(report);
  for (const [role, paths] of Object.entries(report.optionalRoles)) {
    console.log(`${`${role}:`.padEnd(17)}${paths.join(", ") || "<disabled>"}`);
  }
  console.log(`waivers:         ${String(report.waiverCount)}`);
  const present = Object.entries(report.availableTools)
    .filter(([, loc]) => loc !== null)
    .map(([name]) => name);
  console.log(`tools found:     ${present.join(", ")}`);
}

function renderDoctorDiagnostics(report: DoctorReport): void {
  if (report.unsupportedFiles.length > 0) {
    console.log(`uncovered:       ${report.unsupportedFiles.slice(0, 10).join(", ")}`);
  }
  for (const root of report.uncoveredRoots) {
    console.log(
      `verification:    No verification area covers all of source root ${root}. Unmapped new files will fail plan/verify until added to an area (or a baseline area).`,
    );
  }
  for (const warning of report.warnings) {
    console.log(`warning:         ${warning}`);
  }
  if (report.unscannedCodeFiles.length > 0) {
    const extra =
      report.unscannedCodeFiles.length > 10
        ? ` (+${String(report.unscannedCodeFiles.length - 10)} more)`
        : "";
    console.log(`unscanned:       ${report.unscannedCodeFiles.slice(0, 10).join(", ")}${extra}`);
  }
}

function printFindings(items: readonly Finding[]) {
  const width = displayWidth(items);
  const suites = new Map<string, Set<string>>();
  for (const item of items) {
    if (item.rule !== "junit-gate-failed") {
      console.log(formatFinding(item, width));
      continue;
    }
    const messages = suites.get(item.path) ?? new Set<string>();
    messages.add(item.message);
    suites.set(item.path, messages);
  }
  for (const [file, messages] of suites)
    console.log(file + "  [junit-gate-failed] " + [...messages].join(" · "));
}
