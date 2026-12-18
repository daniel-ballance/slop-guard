/**
 * Programmatic API for slop-guard-ts.
 */

export { VERSION, main } from "./cli.ts";
export {
  loadConfig,
  parseConfigText,
  type LayerRule,
  type SlopGuardConfig,
  type Waiver,
} from "./config.ts";
export { runDoctor, type DoctorReport } from "./doctor.ts";
export {
  createFinding,
  findingToDict,
  formatFinding,
  ratchetKey,
  RULE_CATALOG,
  type Finding,
  type FindingRecord,
  type RuleDoc,
} from "./findings.ts";
export {
  evaluateJunitXml,
  evaluateStrykerReport,
  type JunitSummary,
  type StrykerSummary,
} from "./gates.ts";
export { evaluateConformance } from "./gates-conformance.ts";
export { GitTrustError } from "./git.ts";
export { applyInit, type InitAction, type InitOptions } from "./init.ts";
export {
  checkResultToPayload,
  evaluateCheck,
  type CheckOptions,
  type CheckPayload,
  type CheckResult,
} from "./ratchet.ts";
export { scanGitCommit, scanWorkingTree, type ScanReport } from "./scan.ts";
