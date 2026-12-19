import { spawnSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { isDeepStrictEqual } from "node:util";
import { isRecord } from "./syntax.ts";
import { git, sha256, type Plan } from "./verification-plan.ts";

export function receiptPath(root: string, explicit: string | undefined, plan: Plan) {
  if (explicit !== undefined) return path.resolve(root, explicit);
  const suffix = plan.profile === undefined ? "" : "-" + plan.profile;
  const location = git(root, [
    "rev-parse",
    "--git-path",
    "slop-guard-ts-" + sha256(plan.project).slice(0, 16) + suffix + ".json",
  ]);
  return path.resolve(root, location.trimEnd());
}

function save(file: string, data: unknown) {
  if (
    path.basename(file) === "slop-guard.approval" ||
    fs.lstatSync(file, { throwIfNoEntry: false })?.isSymbolicLink()
  )
    throw new Error("Invalid receipt destination.");
  const temp = file + "." + randomUUID();
  fs.writeFileSync(temp, JSON.stringify(data), { flag: "wx", mode: 0o600 });
  fs.renameSync(temp, file);
}

function invalidate(file: string, plan: Plan) {
  const stat = fs.lstatSync(file, { throwIfNoEntry: false });
  if (!stat) return;
  if (!stat.isFile() || path.basename(file) === "slop-guard.approval")
    throw new Error("Invalid receipt destination.");
  const data: unknown = JSON.parse(fs.readFileSync(file, "utf8"));
  if (!isRecord(data) || !("plan" in data) || !("reports" in data))
    throw new Error("Refusing to overwrite a file that is not a verification receipt.");
  save(file, { plan, reports: {}, exit_code: null });
}

export function collect(root: string, file: string, plan: Plan) {
  invalidate(file, plan);
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), "slop-guard-run-"));
  try {
    const [program, ...args] = plan.runner.map((arg) => arg.replaceAll("{evidence}", folder));
    if (!program) throw new Error("Missing verification runner.");
    const result = spawnSync(program, args, {
      cwd: root,
      stdio: ["ignore", 2, 2],
      env: { ...process.env, SLOP_GUARD_EVIDENCE: folder, SLOP_GUARD_PLAN: JSON.stringify(plan) },
    });
    if (result.error) throw result.error;
    const reports: Record<string, string> = {};
    for (const name of plan.reports) {
      let report = path.join(folder, name);
      if (name === "coverage.info" && !fs.existsSync(report))
        report = path.join(folder, "lcov.info");
      if (fs.lstatSync(report, { throwIfNoEntry: false })?.isFile())
        reports[name] = fs.readFileSync(report, "utf8");
    }
    save(file, {
      plan,
      reports,
      report_sha256: Object.fromEntries(
        Object.entries(reports).map(([name, raw]) => [name, sha256(raw)]),
      ),
      exit_code: result.status,
      run_id: process.env["GITHUB_RUN_ID"],
      attempt: process.env["GITHUB_RUN_ATTEMPT"],
    });
  } finally {
    fs.rmSync(folder, { recursive: true, force: true });
  }
}

export function replay(file: string, plan: Plan, folder: string, errors: string[]) {
  const digests: Record<string, string> = {};
  if (!fs.lstatSync(file, { throwIfNoEntry: false })?.isFile()) {
    errors.push("Missing verification receipt. Run verify first.");
    return digests;
  }
  const receipt: unknown = JSON.parse(fs.readFileSync(file, "utf8"));
  if (!isRecord(receipt) || !isDeepStrictEqual(receipt["plan"], plan)) {
    errors.push("Stale evidence. Rerun verify for this exact change and policy.");
    return digests;
  }
  runStatus(receipt, errors);
  const reports = receipt["reports"];
  for (const name of plan.reports) {
    const raw = isRecord(reports) ? reports[name] : undefined;
    if (typeof raw !== "string") {
      errors.push("Missing " + name + ". Have the runner emit it in SLOP_GUARD_EVIDENCE.");
    } else {
      fs.writeFileSync(path.join(folder, name), raw);
      digests[name] = sha256(raw);
    }
  }
  if (!isDeepStrictEqual(digests, receipt["report_sha256"]))
    errors.push("Report digest mismatch. Rerun verify.");
  return digests;
}

function runStatus(receipt: Record<string, unknown>, errors: string[]) {
  for (const [key, variable] of Object.entries({
    run_id: "GITHUB_RUN_ID",
    attempt: "GITHUB_RUN_ATTEMPT",
  })) {
    if (process.env[variable] && process.env[variable] !== receipt[key])
      errors.push("Receipt belongs to another CI " + key);
  }
  if (receipt["exit_code"] !== 0)
    errors.push("Project checks failed (exit " + String(receipt["exit_code"]) + ").");
}
