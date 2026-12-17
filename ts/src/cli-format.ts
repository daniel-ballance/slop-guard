/**
 * Human-readable text renderers for `slop-guard-ts check` and `slop-guard-ts doctor`.
 */

import type { DoctorReport } from "./doctor.ts";
import { findingToDict, formatFinding, type Finding } from "./findings.ts";
import { checkResultToPayload, type CheckResult } from "./ratchet.ts";

/**
 * Render `check` output in JSON or concise text mode (with fail-closed bootstrap guidance).
 */
export function renderCheckOutput(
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
    if (result.bootstrapPolicyWarning) {
      const refLabel = result.policySha?.slice(0, 8) ?? "base";
      console.log(
        `note: \`slop-guard.toml\` does not exist at --policy-ref (${refLabel}); working-tree policy was intentionally not loaded (fail-closed).`,
      );
      console.log(
        "note: For a human-reviewed first-adoption commit, verify locally with `--base <ref> --protect-configs --allow-config-changes` (omitting `--policy-ref` until `slop-guard.toml` is merged to the base branch).",
      );
    }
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
  if (report.unsupportedFiles.length > 0) {
    console.log(`uncovered:       ${report.unsupportedFiles.slice(0, 10).join(", ")}`);
  }
  if (report.unscannedCodeFiles.length > 0) {
    const extra =
      report.unscannedCodeFiles.length > 10
        ? ` (+${String(report.unscannedCodeFiles.length - 10)} more)`
        : "";
    console.log(`unscanned:       ${report.unscannedCodeFiles.slice(0, 10).join(", ")}${extra}`);
  }
  for (const [role, paths] of Object.entries(report.optionalRoles)) {
    console.log(`${`${role}:`.padEnd(17)}${paths.join(", ") || "<disabled>"}`);
  }
  console.log(`waivers:         ${String(report.waiverCount)}`);
  const present = Object.entries(report.availableTools)
    .filter(([, loc]) => loc !== null)
    .map(([name]) => name);
  console.log(`tools found:     ${present.join(", ")}`);
}
