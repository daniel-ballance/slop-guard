import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { isDeepStrictEqual, parseArgs } from "node:util";
import { type SlopGuardConfig } from "./config.ts";
import { type Finding } from "./findings.ts";
import { CONFORMANCE_MANIFEST } from "./gates-conformance.ts";
import { evaluateJunitXml, runOptionalGates } from "./gates.ts";
import { revParseCommit } from "./git.ts";
import { checkResultToPayload, evaluateCheck, type CheckResult } from "./ratchet.ts";
import { isRecord } from "./syntax.ts";
import { changedCoverage } from "./verification-coverage.ts";
import { buildPlan, type Plan, type PlanOptions } from "./verification-plan.ts";
import {
  baseGateInputs,
  classificationErrors,
  classify,
  effectivePolicy,
  type Additions,
} from "./verification-proposal.ts";
import { collect, receiptPath, replay } from "./verification-runner.ts";

function regressions(plan: Plan, raw: string, errors: string[]) {
  const data: unknown = JSON.parse(raw);
  if (!isRecord(data) || data["base_sha"] !== plan.base_sha || !isRecord(data["failures"])) {
    errors.push("Expected regression assertion failures from the merge base.");
    return;
  }
  for (const [name, expected] of plan.regressions) {
    const failure = data["failures"][name];
    if (
      !isRecord(failure) ||
      failure["kind"] !== "assertion" ||
      typeof failure["message"] !== "string" ||
      !failure["message"].includes(expected)
    )
      errors.push(name + " must fail on the base with assertion " + expected);
  }
}

interface Context {
  root: string;
  result: CheckResult;
  config: SlopGuardConfig;
  plan: Plan;
  errors: string[];
}

const SKIPPED =
  "Skipped the runner because this plan cannot pass. Pass --collect-incomplete to collect reports anyway.";

function evaluate(folder: string, { root, result, config, plan, errors }: Context) {
  const observed: Record<string, unknown> = {};
  for (const key of ["junit", "checks"]) {
    const report = path.join(folder, key + ".xml");
    if (!fs.existsSync(report)) continue;
    const names: string[] = [];
    const inventory =
      key === "junit"
        ? {
            root,
            tests: new Set(result.discovered.testFiles.map((file) => path.resolve(root, file))),
          }
        : undefined;
    const gate = evaluateJunitXml(report, key === "junit" ? plan.min_tests : 1, inventory, names);
    observed[key] = {
      ...gate.summary,
      tests: gate.summary.totalCases,
      skipped: gate.summary.skippedCases,
      executed: gate.summary.executedCases,
      failures: gate.summary.failedCases,
      errors: gate.summary.errorCases,
      cases: names.toSorted(),
    };
    errors.push(...gate.findings.map((f) => f.message));
    for (const name of key === "junit" ? plan.tests : plan.checks) {
      if (names.filter((n) => n === name).length !== 1)
        errors.push("Expected exactly one " + key + " case named " + name);
    }
  }
  const coverage = path.join(folder, "coverage.info");
  if (fs.existsSync(coverage))
    observed["coverage"] = changedCoverage(root, fs.readFileSync(coverage, "utf8"), plan, errors);
  const red = path.join(folder, "regressions.json");
  if (fs.existsSync(red)) regressions(plan, fs.readFileSync(red, "utf8"), errors);
  const single = (name: string) =>
    fs.existsSync(path.join(folder, name)) ? [path.join(folder, name)] : undefined;
  const strykerReport = single("stryker.json");
  const reviewed = baseGateInputs(root, config, result);
  const gates = runOptionalGates(root, reviewed.config, reviewed.inventory, {
    junit: undefined,
    minTestsRaw: undefined,
    strykerReport,
    strykerMinScoreRaw: strykerReport ? [String(plan.mutation_score)] : undefined,
    conformanceReport: single("conformance.json"),
    conformanceBase: plan.policy_sha,
    conformanceApproved: result.configChangesAllowed.includes(CONFORMANCE_MANIFEST),
  });
  errors.push(...gates.findings.map((f) => f.message));
  return { ...observed, ...gates.gatePayload };
}

const runnable = (plan: Plan) =>
  plan.runner.length > 0 &&
  (plan.reports.length > 0 || (plan.profile === undefined && Object.keys(plan.areas).length > 0));

function resolve(root: string, tip: string, options: PlanOptions) {
  const result = evaluateCheck(root, undefined, { baseRef: tip, protectConfigs: true });
  const { config, head, additions } = effectivePolicy(root, tip, result);
  const plan = buildPlan(root, config, tip, result.baseSha ?? tip, options);
  return { result, config, head, additions, plan };
}

function reports(context: Context, command: string, explicit: string | undefined) {
  const { root, plan, errors, result } = context;
  if (command === "plan" || !runnable(plan)) return {};
  const receipt = receiptPath(root, explicit, plan);
  if (command === "verify") {
    collect(root, receipt, plan);
    const current = resolve(root, plan.policy_sha, {
      full: plan.full,
      profile: plan.profile ?? null,
    });
    if (
      !isDeepStrictEqual(current.plan, plan) ||
      !isDeepStrictEqual(checkResultToPayload(current.result), checkResultToPayload(result))
    )
      errors.push("Candidate changed during verification. Rerun verify.");
  }
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), "slop-guard-review-"));
  try {
    const digests = replay(receipt, plan, folder, errors);
    try {
      return { receipt, report_sha256: digests, observed: evaluate(folder, context) };
    } catch (error: unknown) {
      errors.push("Invalid verification report. " + String(error));
      return { receipt, report_sha256: digests };
    }
  } finally {
    fs.rmSync(folder, { recursive: true, force: true });
  }
}

function renderPlanSections(plan: Plan) {
  for (const [name, scope] of Object.entries(plan.areas))
    console.log(name + " ← " + scope.join(", "));
  for (const key of ["reports", "tests", "checks", "gates"] as const) {
    if (plan[key].length) console.log(key + "  " + plan[key].join(", "));
  }
  for (const scenario of plan.scenarios ?? []) console.log("scenario  " + scenario);
  if (plan.profile === undefined && plan.available_profiles) {
    for (const [name, checks] of Object.entries(plan.available_profiles))
      console.log("profile " + name + "  " + checks.join(", "));
  }
  if (plan.inactive_areas.length)
    console.log("No matching change or dependency  " + plan.inactive_areas.join(", "));
}

function render(
  { plan, errors, result }: Context,
  command: string,
  ok: boolean,
  additions: Additions,
) {
  const status = command === "plan" ? "PLANNED" : "PASS";
  const profileLabel = plan.profile === undefined ? "" : "  ·  profile " + plan.profile;
  console.log(
    (ok ? status : "INCOMPLETE") +
      "  " +
      String(plan.changed.length) +
      " changed paths  ·  policy " +
      plan.policy_sha.slice(0, 10) +
      "  ·  base " +
      plan.base_sha.slice(0, 10) +
      profileLabel,
  );
  renderPlanSections(plan);
  if (!plan.reports.length) console.log("Static checks only. No report requirements matched.");
  for (const [name, spans] of Object.entries(plan.lines))
    console.log(
      "coverage  " + name + "  " + spans.map(([a, b]) => String(a) + "-" + String(b)).join(", "),
    );
  renderAdditions(additions);
  for (const item of result.violations) console.log("FAIL  " + item.path + "  " + item.message);
  for (const issue of errors) console.log("FAIL  " + issue);
}

function selectProfile(profiles: readonly string[] | undefined): string | null {
  if (!profiles?.length) return null;
  if (profiles.length > 1) throw new Error("Select at most one --profile for verification.");
  return profiles[0] ?? null;
}

function parse(command: string, argv: readonly string[]) {
  const { values, positionals } = parseArgs({
    args: [...argv],
    allowPositionals: true,
    options: {
      base: { type: "string", multiple: true },
      profile: { type: "string", multiple: true },
      json: { type: "boolean" },
      receipt: { type: "string" },
      "collect-incomplete": { type: "boolean", default: false },
      full: { type: "boolean", default: false },
    },
  });
  const ref = values.base?.[0];
  if (
    !ref ||
    values.base?.length !== 1 ||
    positionals.length > 1 ||
    (command === "plan" && values.receipt !== undefined) ||
    (command !== "verify" && values["collect-incomplete"])
  )
    throw new Error(command + " requires [path] --base <ref>.");
  const root = fs.realpathSync(positionals[0] ?? ".");
  return { root, ref, values, profile: selectProfile(values.profile) };
}

export function verification(
  command: string,
  argv: readonly string[],
  version: (v: string | null) => Finding | null,
) {
  const { root, ref, values, profile } = parse(command, argv);
  const tip = revParseCommit(root, ref);
  const { result, config, head, additions, plan } = resolve(root, tip, {
    full: values.full,
    profile,
  });
  const errors: string[] = [];
  const mismatch = version(result.config.requiredVersion);
  if (mismatch) errors.push(mismatch.message);
  const report = classify(plan, config, head);
  errors.push(...planErrors(plan, report));
  const context = { root, result, config, plan, errors };
  const skip =
    command === "verify" && runnable(plan) && report !== null && !values["collect-incomplete"];
  if (skip) errors.push(SKIPPED);
  const evidence = skip ? {} : reports(context, command, values.receipt);
  const ok = result.ok && errors.length === 0;
  if (values.json)
    console.log(
      JSON.stringify(
        {
          ...checkResultToPayload(result),
          schema_version: 1,
          command,
          plan,
          ...policyFields(additions, report),
          ok,
          missing: errors,
          ...evidence,
        },
        null,
        2,
      ),
    );
  else {
    render(context, command, ok, additions);
    displayObserved(evidence);
  }
  return ok ? 0 : 1;
}

function planErrors(plan: Plan, report: ReturnType<typeof classify>) {
  const errors = report ? classificationErrors(report) : [];
  if (plan.reports.length && !plan.runner.length)
    errors.push("Configure verification.runner in the reviewed base policy.");
  return errors;
}

function policyFields(additions: Additions, report: ReturnType<typeof classify>) {
  const added = Object.keys(additions).length > 0;
  return {
    verification_policy_source: added ? "base+approved_additions" : "base",
    ...(added ? { approved_additions: additions } : {}),
    ...(report ? { classification: report } : {}),
  };
}

function renderAdditions(additions: Additions) {
  for (const [area, added] of Object.entries(additions)) {
    for (const [key, items] of Object.entries(added))
      console.log(
        "approved addition  " +
          area +
          "  " +
          key +
          "  " +
          items.map((item) => (Array.isArray(item) ? item.join(": ") : item)).join(", "),
      );
  }
}

function displayObserved(evidence: object) {
  if ("observed" in evidence && isRecord(evidence.observed)) {
    for (const key of ["junit", "checks"]) {
      const summary = evidence.observed[key];
      if (isRecord(summary))
        console.log(
          key +
            "  " +
            String(summary["executed"]) +
            " executed · " +
            String(summary["skipped"]) +
            " skipped",
        );
    }
  }
}
