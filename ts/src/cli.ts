#!/usr/bin/env node
/**
 * Command-line interface for slop-guard-ts (`init`, `check`, `approve`, `explain`, `doctor`).
 */

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";
import { verification } from "./verification.ts";
import semver from "semver";
import { approve } from "./approve.ts";
import { renderCheckOutput, renderDoctorText } from "./cli-format.ts";
import { runDoctor } from "./doctor.ts";
import { createFinding, RULE_CATALOG, type Finding } from "./findings.ts";
import { CONFORMANCE_MANIFEST } from "./gates-conformance.ts";
import { runOptionalGates } from "./gates.ts";
import { GitTrustError } from "./git.ts";
import { adoptionNotes, initialize } from "./init.ts";
import { evaluateCheck } from "./ratchet.ts";

export const VERSION = "0.3.0";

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

function singleArgument(args: readonly string[]): string | undefined {
  if (args.length > 1) throw new Error("Expected at most one positional argument.");
  return args[0];
}

function resolveTargetDir(rawPath: string | undefined): string {
  const targetRoot = path.resolve(rawPath ?? ".");
  if (!fs.existsSync(targetRoot)) {
    throw new Error(`Target path does not exist: '${targetRoot}'.`);
  }
  if (!fs.statSync(targetRoot).isDirectory()) {
    throw new Error(`Target path must be a repository directory, not a file: '${targetRoot}'.`);
  }
  return targetRoot;
}

function runCheckCommand(argv: readonly string[]): number {
  const { values, positionals } = parseArgs({
    args: [...argv],
    allowPositionals: true,
    options: {
      base: { type: "string", multiple: true },
      junit: { type: "string", multiple: true },
      "min-tests": { type: "string", multiple: true },
      "conformance-report": { type: "string", multiple: true },
      "stryker-report": { type: "string", multiple: true },
      "stryker-min-score": { type: "string", multiple: true },
      "protect-configs": { type: "boolean", default: false },
      json: { type: "boolean", default: false },
    },
  });

  const targetRoot = resolveTargetDir(singleArgument(positionals));
  if ((values.base?.length ?? 0) > 1) throw new Error("--base may only be supplied once.");
  const result = evaluateCheck(targetRoot, undefined, {
    baseRef: values.base?.[0] ?? null,
    protectConfigs: values["protect-configs"],
  });
  const { config } = result;
  const versionErr = checkRequiredVersion(config.requiredVersion);
  const gates = runOptionalGates(targetRoot, config, result.discovered, {
    junit: values.junit,
    minTestsRaw: values["min-tests"],
    conformanceReport: values["conformance-report"],
    conformanceBase: result.policySha ?? values.base?.[0] ?? null,
    conformanceApproved: result.configChangesAllowed.includes(CONFORMANCE_MANIFEST),
    strykerReport: values["stryker-report"],
    strykerMinScoreRaw: values["stryker-min-score"],
  });

  const allViolations = [
    ...(versionErr !== null ? [versionErr] : []),
    ...gates.findings,
    ...result.violations,
  ];
  renderCheckOutput(result, allViolations, gates.gatePayload, values.json, targetRoot);
  return allViolations.length === 0 ? 0 : 1;
}

function runApproveCommand(argv: readonly string[]): number {
  const { values, positionals } = parseArgs({
    args: [...argv],
    allowPositionals: true,
    options: { base: { type: "string", multiple: true } },
  });
  if (values.base?.length !== 1 || !values.base[0])
    throw new Error("approve requires exactly one --base <ref>.");
  return approve(resolveTargetDir(singleArgument(positionals)), values.base[0]);
}

function runInitCommand(argv: readonly string[]): number {
  const { values, positionals } = parseArgs({
    args: [...argv],
    allowPositionals: true,
    options: {
      "dry-run": { type: "boolean", default: false },
      profile: { type: "string", default: "strict" },
      github: { type: "boolean", default: false },
      react: { type: "boolean" },
      "node-version": { type: "string", default: "26" },
      json: { type: "boolean", default: false },
    },
  });
  const actions = initialize(resolveTargetDir(singleArgument(positionals)), {
    dryRun: values["dry-run"],
    profile: values.profile,
    includeGithub: values.github,
    nodeVersion: values["node-version"],
    ...(values.react !== undefined ? { enableReact: values.react } : {}),
  });
  const warnings = adoptionNotes(positionals[0] ?? ".", actions);
  if (values.json) {
    console.log(
      JSON.stringify(
        {
          schema_version: 1,
          warnings,
          dry_run: values["dry-run"],
          actions: actions.map((a) => ({
            path: a.relPath,
            kind: a.kind,
            ...(values["dry-run"] ? { content: a.content } : {}),
          })),
        },
        null,
        2,
      ),
    );
    return 0;
  }
  for (const warning of warnings) console.log("Review  " + warning);
  if (actions.length === 0) {
    console.log("slop-guard-ts init: repository is already configured (no changes needed).");
    return 0;
  }
  const prefix = values["dry-run"] ? "[dry-run] " : "";
  for (const action of actions) {
    if (values["dry-run"]) console.log(action.content);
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
  const rule = singleArgument(positionals);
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
  const doc = Object.hasOwn(RULE_CATALOG, rule) ? RULE_CATALOG[rule] : undefined;
  if (doc === undefined) {
    throw new Error(`Unknown rule: '${rule}'. Run \`slop-guard-ts explain\` to list rules.`);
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
  const report = runDoctor(resolveTargetDir(singleArgument(positionals)));
  if (values.json) {
    console.log(JSON.stringify(report, null, 2));
    return 0;
  }
  renderDoctorText(report, VERSION);
  return 0;
}

const APPROVAL_HELP =
  "slop-guard.approval records owner approval of the exact protected changes and applies the head policy to both scans when it matches. After review, a person at a terminal must run slop-guard-ts approve [path] --base <ref> and commit the record.";

const USAGE: Readonly<Record<string, string>> = {
  check:
    "[path] [--base <ref> [--protect-configs]] [--junit <xml> [--min-tests <n>]]... [--conformance-report <json>] [--stryker-report <json> [--stryker-min-score <score>]]",
  plan: "[path] --base <ref> [--full] [--profile <name>]",
  verify:
    "[path] --base <ref> [--full] [--profile <name>] [--receipt <file>] [--collect-incomplete] (executes the base policy runner in the project)",
  evidence: "[path] --base <ref> [--full] [--profile <name>] [--receipt <file>]",
  approve: "[path] --base <ref>",
  doctor: "[path]",
  init: "[path] [--dry-run] [--profile strict|integrity] [--github] [--react] [--node-version <version>]",
  explain: "[rule]",
};

const SUBCOMMANDS: Readonly<Record<string, (argv: readonly string[]) => number>> = {
  check: runCheckCommand,
  plan: (args) => verification("plan", args, checkRequiredVersion),
  verify: (args) => verification("verify", args, checkRequiredVersion),
  evidence: (args) => verification("evidence", args, checkRequiredVersion),

  approve: runApproveCommand,
  init: runInitCommand,
  explain: runExplainCommand,
  doctor: runDoctorCommand,
};

/**
 * Main CLI entrypoint returning process exit code (0 pass, 1 violations, 2 CLI/config/git error).
 */
export function main(argv: readonly string[] = process.argv.slice(2)): number {
  try {
    return route(argv);
  } catch (error: unknown) {
    const prefix = error instanceof GitTrustError ? "git trust error" : "error";
    const msg = error instanceof Error ? error.message : String(error);
    if (argv.includes("--json"))
      console.log(JSON.stringify(errorPayload(msg, error instanceof GitTrustError)));
    console.error(`slop-guard-ts ${prefix}: ${msg}`);
    return 2;
  }
}

function route(argv: readonly string[]) {
  if (argv.some((arg) => arg === "--policy-ref" || arg.startsWith("--policy-ref="))) {
    throw new Error(
      "slop-guard-ts error: --policy-ref was removed. The policy is now read from --base.",
    );
  }
  if (
    argv.some(
      (arg) => arg === "--allow-config-changes" || arg.startsWith("--allow-config-changes="),
    )
  ) {
    throw new Error(
      "slop-guard-ts error: --allow-config-changes was removed in 0.3.0. An owner records approval with slop-guard-ts approve --base <ref> at a terminal and commits slop-guard.approval.",
    );
  }
  const first = argv[0];
  if (first === "--version" || first === "-V") {
    console.log(`slop-guard-ts ${VERSION}`);
    return 0;
  }
  if (first === undefined || first === "--help" || first === "-h") {
    console.log(
      "Usage: slop-guard-ts <plan|verify|evidence|check|approve|init|explain|doctor> [options]",
    );
    console.log(APPROVAL_HELP);
    return first === undefined ? 2 : 0;
  }
  return dispatch(first, argv);
}

function dispatch(first: string, argv: readonly string[]): number {
  const handler = Object.hasOwn(SUBCOMMANDS, first) ? SUBCOMMANDS[first] : undefined;
  if (handler === undefined) {
    throw new Error(
      `Unknown command: '${first}'. Expected plan, verify, evidence, check, approve, init, explain, or doctor.`,
    );
  }
  if (argv.includes("-h") || argv.includes("--help")) {
    const json = first === "approve" ? "" : " [--json]";
    console.log(`Usage: slop-guard-ts ${first} ${USAGE[first]}${json}`);
    if (first === "approve" || first === "check") console.log(APPROVAL_HELP);
    return 0;
  }
  return handler(argv.slice(1));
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

function errorPayload(error: string, git: boolean) {
  const result = { schema_version: 1, ok: false, error };
  if (error.startsWith("Unable to resolve git commit ref"))
    return {
      ...result,
      error_code: "unresolved_base",
      hint: "Fetch the target ref and pass its name or SHA to --base.",
    };
  return git
    ? {
        ...result,
        error_code: "git_error",
        hint: "Check repository history, the index and the requested ref.",
      }
    : {
        ...result,
        error_code: "invalid_input",
        hint: "Check command options, paths and policy with doctor.",
      };
}
