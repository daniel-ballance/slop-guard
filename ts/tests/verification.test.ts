import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { expect, it, vi } from "vitest";
import { capture, repo, commit } from "./policy-repo.ts";
import { parseVerification } from "../src/verification-policy.ts";
import { changedCoverage } from "../src/verification-coverage.ts";
import { buildPlan } from "../src/verification-plan.ts";
import { loadConfig } from "../src/config.ts";
import { createFinding } from "../src/findings.ts";
import { diffFindingsAgainstBase } from "../src/ratchet.ts";
import { revParseCommit } from "../src/git.ts";

const runner = [
  'const fs=require("node:fs"), path=require("node:path");',
  "const plan=JSON.parse(process.env.SLOP_GUARD_PLAN);",
  "function emit(n,text){fs.writeFileSync(path.join(process.env.SLOP_GUARD_EVIDENCE,n),text)}",
  'emit("junit.xml",\'<testsuite><testcase name="filter"/></testsuite>\');',
  'emit("checks.xml",\'<testsuite><testcase name="browser"/></testsuite>\');',
  'emit("coverage.info","SF:src/a.ts\\nDA:1,1\\nBRDA:1,0,0,1\\nend_of_record\\n");',
  'emit("regressions.json",JSON.stringify({base_sha:plan.base_sha,failures:{filter:{kind:"assertion",message:"expected one order"}}}));',
].join("\n");

function project(program = runner) {
  const root = repo(
    [
      "[ts]",
      'source_roots=["src"]',
      "[ts.verification]",
      "runner = " + JSON.stringify([process.execPath, "-e", program]),
      "[[ts.verification.areas]]",
      'id="orders"',
      'paths=["src/a.ts"]',
      'needs=["ui"]',
      'gates=["branches"]',
      'regressions={filter="expected one order"}',
      "[[ts.verification.areas]]",
      'id="ui"',
      'needs=["orders"]',
      'checks=["browser"]',
    ].join("\n"),
  );
  fs.writeFileSync(path.join(root, "src/a.ts"), "export const a=2;\n");
  return root;
}

function args(root: string, cmd: string) {
  return [cmd, root, "--base", "HEAD", "--json"];
}

it("requires the union of transitive checks, validates new reports and binds replay to the change", () => {
  const root = project();
  const run = capture();
  expect(run(args(root, "plan"))).toMatchObject({
    code: 0,
    json: {
      plan: {
        areas: { ui: ["required by orders"] },
        lines: { "src/a.ts": [[1, 1]] },
        tests: ["filter"],
      },
    },
  });
  expect(run(args(root, "evidence")).stdout).toContain("Missing verification receipt");
  const result = run(args(root, "verify"));
  expect(result).toMatchObject({
    code: 0,
    json: {
      runner_seconds: expect.any(Number),
      observed: { coverage: { "src/a.ts": { measured: [1], missed: [] } } },
    },
  });
  expect(run(args(root, "evidence")).code).toBe(0);
  expect(run(["evidence", root, "--base", "HEAD"]).stdout).toContain("PASS");
  expect(run(["verify", root, "--base", "HEAD"]).stdout).toMatch(/Runner {2}\d+\.\d{3}s/);
  fs.writeFileSync(path.join(root, "src/a.ts"), "export const a=3;\n");
  expect(run(args(root, "evidence")).stdout).toContain("Stale evidence");
});

it.each([
  ["DA:1,1", "DA:1,0", "zero executions"],
  ["DA:1,1", "DA:2,1", "no LCOV"],
  ["BRDA:1,0,0,1", "BRDA:1,0,0,-", "untested decisions"],
  ['name="filter"', 'name="other"', "exactly one junit"],
  ['name="browser"', 'name="other"', "exactly one checks"],
  ['name="browser"/>', 'name="browser"><skipped/></testcase>', "skipped"],
  ['kind:"assertion"', 'kind:"infrastructure"', "must fail"],
  ["expected one order", "unrelated", "must fail"],
  ["base_sha:plan.base_sha", 'base_sha:"wrong"', "merge base"],
  ["checks.xml", "absent.xml", "Missing checks.xml"],
])("fails when a report changes %s to %s", (before, after, issue) => {
  const root = project(runner.replace(before, after));
  const result = capture()(args(root, "verify"));
  expect(result.code).toBe(1);
  expect(result.json).toMatchObject({
    missing: expect.arrayContaining([expect.stringContaining(issue)]),
  });
});

it("fails when the project changes while running or exits unsuccessfully", () => {
  const run = capture();
  const root = project(
    runner +
      '\nemit("failure.json","{}");fs.writeFileSync("src/a.ts","export const a=9;");process.exitCode=3;',
  );
  const out = run(args(root, "verify"));
  expect(out.code).toBe(1);
  expect(out.stdout).toContain("Candidate changed");
  expect(out.stdout).toContain("exit 3");
  expect(out.json).toMatchObject({ report_sha256: { "failure.json": expect.any(String) } });
});

it("uses the working-tree policy and surfaces verification weakenings on policy removal", () => {
  const root = project();
  fs.writeFileSync(path.join(root, "slop-guard.toml"), "[ts]\n");
  fs.renameSync(path.join(root, "src/a.ts"), path.join(root, "src/new.ts"));
  const run = capture();
  const result = run(args(root, "plan"));
  expect(result).toMatchObject({
    code: 1,
    json: {
      policy_weakenings: expect.arrayContaining([
        "verification.runner removed",
        "verification area 'orders' removed",
      ]),
      missing: expect.arrayContaining([expect.stringContaining("verification.runner")]),
    },
  });
  expect(run(["plan", root, "--base", "HEAD"]).stdout).toContain("Notice  Policy weakened");
});

it("requires a runner for sources, skips docs, and structures bad arguments and bad refs", () => {
  const root = repo("[ts]\n");
  const run = capture();
  fs.writeFileSync(path.join(root, "notice.md"), "Read me");
  expect(run(args(root, "verify"))).toMatchObject({ code: 0, json: { plan: { reports: [] } } });
  fs.writeFileSync(path.join(root, "src/new.ts"), "export const n=1;");
  expect(run(args(root, "verify"))).toMatchObject({
    code: 1,
    json: { missing: [expect.stringContaining("verification.runner")] },
  });
  for (const argv of [
    ["plan"],
    ["check", root, "--base", "absent"],
    ["check", "--unknown"],
    ["unknown"],
  ])
    expect(run([...argv, "--json"])).toMatchObject({
      code: 2,
      json: {
        schema_version: 1,
        ok: false,
        error: expect.any(String),
        error_code: argv.includes("absent") ? "unresolved_base" : "invalid_input",
        hint: expect.any(String),
      },
    });
});

it.each([
  { runner: "script" },
  { areas: [{ id: "x", paths: ["../src"] }] },
  { areas: [{ id: "x", needs: ["unknown"] }] },
  { areas: [{ id: "x", gates: ["optional"] }] },
  { areas: [{ id: "x" }, { id: "x" }] },
  { min_tests: 0 },
  { mutation_score: NaN },
  { bad: "rule" },
  { areas: false },
  { runner: [""] },
])("rejects invalid verification policy %j", (data) => {
  expect(() => parseVerification(data)).toThrow(/verification/i);
});

it("rejects malformed or duplicate coverage data", () => {
  const root = project();
  const base = revParseCommit(root, "HEAD");
  const plan = buildPlan(root, loadConfig(root), base, base);
  for (const raw of [
    "DA:1,-1",
    "DA:1,2\nDA:1,3",
    "BRDA:1,1,2,x",
    "DA:1,NaN",
    "SF:src/a.ts",
    "end_of_record",
  ])
    expect(() =>
      changedCoverage(root, "SF:src/a.ts\n" + raw + "\nend_of_record", plan, []),
    ).toThrow(/DA|LCOV/i);
  expect(() => changedCoverage(root, "SF:src/a.ts\n", plan, [])).toThrow("Truncated");
});

it("shows the actual metric allowance and reports policy weakenings when base is stricter", () => {
  const root = repo("[ts]\nmax_file_loc=1\n");
  const file = path.join(root, "src/a.ts");
  fs.writeFileSync(file, "export const x=1;\nexport const y=2;\n");
  commit(root);
  const base = revParseCommit(root, "HEAD");
  fs.writeFileSync(
    path.join(root, "slop-guard.toml"),
    "[ts]\nmax_file_loc=1\nmax_function_loc=5\n",
  );
  commit(root);
  const target = revParseCommit(root, "HEAD");
  execFileSync("git", ["switch", "-q", "--detach", base], { cwd: root });
  fs.appendFileSync(file, "export const z=3;\n");
  const out = capture()(["check", root, "--base", target, "--json"]);
  expect(out).toMatchObject({
    code: 1,
    json: {
      policy_weakenings: ["max_function_loc raised 5 -> 60"],
      violations: [
        {
          reason: "growth",
          target: 1,
          previous: 2,
          ceiling: 2,
          delta: 1,
          fails_check: true,
          blocking: false,
        },
      ],
    },
  });
});

it("previews the exact integrity policy and preserves suppressions as failures", () => {
  const root = repo();
  const run = capture();
  const init = ["init", root, "--profile", "integrity", "--github"];
  const preview = run([...init, "--dry-run", "--json"]);
  expect(preview.stdout).toContain("disabled_rules");
  expect(fs.existsSync(path.join(root, "slop-guard.toml"))).toBe(false);
  expect(run(init).code).toBe(0);
  expect(preview.json).toMatchObject({
    actions: [
      { content: fs.readFileSync(path.join(root, "slop-guard.toml"), "utf8") },
      { content: expect.stringContaining("trusted-static") },
    ],
  });
  fs.writeFileSync(path.join(root, "src/a.ts"), "// Partner rounds per item\nexport const a=1;");
  expect(run(["check", root]).code).toBe(0);
  fs.writeFileSync(path.join(root, "src/a.ts"), "// @ts-ignore\nexport const a=1;");
  expect(run(["check", root]).code).toBe(1);
});

it("catches the untested order filter when aggregate checks pass or the return counter is absent", () => {
  const root = repo("[ts]\n");
  const file = path.join(root, "src/a.ts");
  fs.writeFileSync(
    file,
    [
      "export function orders(rows: string[], status?: string) {",
      "  if (status === undefined) return rows;",
      "  return rows.filter(row => row === status);",
      "}",
    ].join("\n"),
  );
  const base = revParseCommit(root, "HEAD");
  const plan = buildPlan(root, loadConfig(root), base, base);
  for (const counter of ["DA:3,0", "", "DA:3,3"]) {
    const errors: string[] = [];
    changedCoverage(root, "SF:src/a.ts\nDA:2,12\n" + counter + "\nend_of_record", plan, errors);
    expect(errors.length).toBe(counter === "DA:3,3" ? 0 : 1);
  }
});

it("replays full verification against an unchanged tree and refuses altered report bytes", () => {
  const root = project();
  fs.writeFileSync(path.join(root, "src/a.ts"), "export const a = 1;");
  const run = capture();
  const receipt = path.join(root, ".git", "full.json");
  const flags = ["--full", "--receipt", receipt];
  expect(run([...args(root, "verify"), ...flags])).toMatchObject({
    code: 0,
    json: {
      plan: { full: true, changed: [], lines: {} },
      observed: { coverage: { "src/a.ts": { measured: [1] } } },
    },
  });
  expect(run([...args(root, "evidence"), ...flags]).code).toBe(0);
  fs.writeFileSync(
    receipt,
    fs
      .readFileSync(receipt, "utf8")
      .replace('"junit.xml":"<testsuite>', '"junit.xml":"<testsuite >'),
  );
  expect(run([...args(root, "evidence"), ...flags]).stdout).toContain("digest mismatch");
});

it("requires real production coverage before the first source edit", () => {
  const root = project(runner.replace("DA:1,1", "DA:999,1"));
  fs.writeFileSync(path.join(root, "src/a.ts"), "export const a = 1;");
  const result = capture()([...args(root, "verify"), "--full"]);
  expect(result.code).toBe(1);
  expect(result.stdout).toContain("First-edit coverage");
});

it("previews standalone TS scripts and flags missing roots on empty projects", () => {
  const root = repo();
  fs.renameSync(path.join(root, "src/a.ts"), path.join(root, "app.ts"));
  fs.rmdirSync(path.join(root, "src"));
  const run = capture();
  expect(run(["init", root, "--dry-run"]).stdout).toContain("app.ts");
  fs.unlinkSync(path.join(root, "app.ts"));
  expect(run(["init", root, "--dry-run"]).stdout).toContain("No sources found");
});

it("diagnoses invalid working-tree policy as a structured input error", () => {
  const root = project();
  fs.writeFileSync(path.join(root, "slop-guard.toml"), "[ts]\nunknown_key=true\n");
  const out = capture()(args(root, "plan"));
  expect(out).toMatchObject({
    code: 2,
    json: {
      ok: false,
      error_code: "invalid_input",
      error: expect.stringContaining("unknown_key"),
    },
  });
});

it("keeps the static schema compatible with legacy scanners and rejects conflicting policies", () => {
  const root = repo('[ts]\n[ts-verification]\nrunner = ["vitest"]\n');
  expect(loadConfig(root, "HEAD").verification.runner).toEqual(["vitest"]);
  fs.appendFileSync(path.join(root, "slop-guard.toml"), "\n[ts.verification]\n");
  expect(() => loadConfig(root)).toThrow("Duplicate verification policy");
  fs.writeFileSync(path.join(root, "slop-guard.toml"), "[ts-verification]");
  expect(() => loadConfig(root)).toThrow("static policy");
});

it("maps multiline statements and initializers but keeps every actual miss", () => {
  const root = project();
  const base = revParseCommit(root, "HEAD");
  const plan = buildPlan(root, loadConfig(root), base, base);
  fs.writeFileSync(
    path.join(root, "src/a.ts"),
    "let spare: number;\nconst x =\n  Math.max(\n    1,2);\n",
  );
  plan.lines["src/a.ts"] = [[4, 4]];
  const errors: string[] = [];
  const report = "SF:src/a.ts\nDA:3,1\nBRDA:3,0,0,1\nend_of_record";
  const summary = changedCoverage(root, report, plan, errors);
  expect(errors).toEqual([]);
  expect(summary["src/a.ts"]).toMatchObject({ statement_lines: [3] });
  changedCoverage(root, report.replace("DA:3,1", "DA:3,0"), plan, errors);
  expect(errors[0]).toContain("zero executions");
  plan.lines["src/a.ts"] = [[1, 3]];
  expect(changedCoverage(root, report, plan, [])).toMatchObject({ "src/a.ts": { unmeasured: [] } });
});

it("handles LCOV alternate names and invalidates the old receipt before rerunning", () => {
  const root = project(runner.replace("coverage.info", "lcov.info"));
  const run = capture();
  const file = path.join(root, ".git", "verification.json");
  const request = [...args(root, "verify"), "--receipt", file];
  expect(run(request).code).toBe(0);
  expect(run(request).code).toBe(0);
  fs.writeFileSync(file, "{}");
  expect(run(request).stdout).toContain("Refusing to overwrite");
  expect(fs.readFileSync(file, "utf8")).toBe("{}");
  fs.unlinkSync(file);
  fs.symlinkSync("config", file);
  expect(run(request).stdout).toContain("Invalid receipt destination");
});

it("refuses a destination replaced during a run", () => {
  const root = project(runner + '\nfs.symlinkSync("config",".git/receipt.json")');
  expect(capture()([...args(root, "verify"), "--receipt", ".git/receipt.json"]).stdout).toContain(
    "Invalid receipt destination",
  );
});

it("refuses a previous CI attempt and exercises the discovered test inventory", () => {
  const root = project();
  fs.mkdirSync(path.join(root, "tests"));
  fs.writeFileSync(
    path.join(root, "tests/example.test.ts"),
    'import {it, expect} from "vitest"; it("filter",()=>expect(1).toBe(1));',
  );
  fs.writeFileSync(path.join(root, "src/a.ts"), "export const a = 1;");
  commit(root);
  fs.writeFileSync(path.join(root, "src/a.ts"), "export const a = 2;");
  const run = capture();
  vi.stubEnv("GITHUB_RUN_ATTEMPT", "1");
  try {
    const first = run(args(root, "verify"));
    expect(first.code).toBe(0);
    vi.stubEnv("GITHUB_RUN_ATTEMPT", "2");
    expect(run(args(root, "evidence")).stdout).toContain("another CI attempt");
  } finally {
    vi.unstubAllEnvs();
  }
});

it("groups nonpassing cases and explains inactive and invalid selections", () => {
  const root = project();
  const run = capture();
  fs.writeFileSync(
    path.join(root, "failed.xml"),
    '<testsuite><testcase name="skip"><skipped/></testcase></testsuite>',
  );
  expect(run(["check", root, "--junit", "failed.xml"]).stdout).toContain("junit-gate-failed");
  expect(run(["init", root, "--profile", "bad"]).code).toBe(2);
  fs.writeFileSync(path.join(root, "src/a.ts"), "export const a = 1;");
  expect(run(["plan", root, "--base", "HEAD"]).stdout).toContain("No matching change");
});

it.each([
  ["BRDA:1,0,0,1", "BRDA:1,,0,1", "Invalid verification report"],
  ["BRDA:1,0,0,1", "", "no branch data"],
])("validates required branch instrumentation %s to %s", (before, after, error) => {
  const root = project(runner.replace(before, after));
  expect(capture()(args(root, "verify")).stdout).toContain(error);
});

const metric = (metricValue: number) =>
  createFinding({
    rule: "max-function-loc",
    path: "src/a.ts",
    line: 1,
    symbol: "callback",
    metricValue,
    message: "Too long.",
  });

it("does not invent a previous size or reuse an allowance for ambiguous metric identities", () => {
  const diff = diffFindingsAgainstBase(
    [metric(62), metric(80), metric(81)],
    [metric(62), metric(73)],
    new Map(),
  );
  expect(diff.grandfatheredCount).toBe(1);
  expect(diff.violations.map((finding) => finding.reason)).toEqual(["unmatched", "unmatched"]);
  expect(diff.violations.every((finding) => finding.previous === undefined)).toBe(true);
});
