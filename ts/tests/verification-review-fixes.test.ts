import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { expect, it } from "vitest";
import { loadConfig } from "../src/config.ts";
import { uncoveredRoots } from "../src/doctor.ts";
import { isRecord } from "../src/syntax.ts";
import { approvalNotes } from "../src/verification-proposal.ts";
import { capture, commit, recordApproval, repo } from "./policy-repo.ts";

const runner = [
  'const fs=require("node:fs"), path=require("node:path");',
  "const out=process.env.SLOP_GUARD_EVIDENCE;",
  "const cases=process.argv.slice(1).map(n=>'<testcase name=\"'+n+'\"/>').join(\"\");",
  'fs.writeFileSync(path.join(out,"junit.xml"),"<testsuite>"+cases+"</testsuite>");',
  'fs.writeFileSync(path.join(out,"checks.xml"),\'<testsuite><testcase name="live"/></testsuite>\');',
  'const lcov=["src/a.ts","src/http/h.ts","src/shared/s.ts","src/domain/b.ts"].filter(n=>fs.existsSync(n)).map(n=>"SF:"+n+"\\nDA:1,1\\nBRDA:1,0,0,1\\nend_of_record\\n").join("");',
  'fs.writeFileSync(path.join(out,"coverage.info"),lcov);',
  'fs.writeFileSync(path.join(out,"regressions.json"),\'{"base_sha":"none","failures":{}}\');',
  'if (fs.existsSync("stryker.fixture.json")) fs.copyFileSync("stryker.fixture.json",path.join(out,"stryker.json"));',
  'if (fs.existsSync("after-run.txt")) fs.writeFileSync(fs.readFileSync("after-run.txt","utf8").trim(),"after approval\\n");',
].join("\n");

const head = (extra: string[] = []) => [
  "[ts]",
  'source_roots = ["src"]',
  'test_roots = ["tests"]',
  ...extra,
  "[ts-verification]",
  "runner = " + JSON.stringify([process.execPath, "-e", runner, "filter", "shared_case"]),
  "min_tests = 2",
  "mutation_score = 0.9",
];
const transport = [
  "[[ts-verification.areas]]",
  'id = "transport"',
  'paths = ["src/http"]',
  'tests = ["filter"]',
  'checks = ["live"]',
  'gates = ["branches"]',
  'needs = ["shared"]',
  'regressions = { filter = "expected one" }',
  'profile_checks = { ios = ["old"] }',
];
const shared = (tests = '["shared_case"]') => [
  "[[ts-verification.areas]]",
  'id = "shared"',
  'paths = ["src/shared"]',
  "tests = " + tests,
];
const base = [...head(), ...transport, ...shared()].join("\n");
const ignored = "after-run.txt\nstryker.fixture.json\n";

function project(policy = base, nested = false) {
  const top = repo();
  const root = nested ? path.join(top, "sub") : top;
  for (const dir of ["src/http", "src/shared", "tests"])
    fs.mkdirSync(path.join(root, dir), { recursive: true });
  fs.writeFileSync(path.join(root, "slop-guard.toml"), policy);
  fs.writeFileSync(path.join(root, ".gitignore"), ignored);
  fs.writeFileSync(path.join(root, "src/http/h.ts"), "export const h = 1;\n");
  fs.writeFileSync(path.join(root, "src/shared/s.ts"), "export const s = 1;\n");
  fs.writeFileSync(
    path.join(root, "tests/h.test.ts"),
    'import { it, expect } from "vitest"; it("filter", () => expect(1).toBe(1)); it("shared_case", () => expect(1).toBe(1));\n',
  );
  if (nested) {
    fs.mkdirSync(path.join(top, ".github"));
    fs.writeFileSync(path.join(top, ".github/a"), "orig\n");
  }
  commit(top);
  return root;
}

const args = (root: string, cmd: string, extra: string[] = []) => [
  cmd,
  root,
  "--base",
  "HEAD",
  "--json",
  ...extra,
];
const write = (root: string, name: string, text: string) => {
  fs.mkdirSync(path.dirname(path.join(root, name)), { recursive: true });
  fs.writeFileSync(path.join(root, name), text);
};
const kept = ["tests", "checks", "gates", "regressions", "runner", "min_tests", "mutation_score"];
const planOf = (json: unknown) => {
  const plan = isRecord(json) ? json["plan"] : null;
  if (!isRecord(plan)) throw new Error("Expected a plan.");
  return plan;
};
const pick = (json: unknown) => {
  const plan = planOf(json);
  return Object.fromEntries(kept.map((key) => [key, plan[key]]));
};

it("leaves the base plan untouched when an approved policy weakens it or adds areas", () => {
  const root = project();
  write(root, "src/http/h.ts", "export const h = 2;\n");
  const run = capture();
  const reviewed = pick(run(args(root, "plan")).json);
  write(
    root,
    "slop-guard.toml",
    [
      "[ts]",
      'source_roots = ["src"]',
      'test_roots = ["tests"]',
      "[ts-verification]",
      'runner = ["true"]',
      "min_tests = 1",
      "mutation_score = 0.1",
      "[[ts-verification.areas]]",
      'id = "renamed"',
      'paths = ["src/http"]',
      'regressions = { filter = "anything" }',
      "[[ts-verification.areas]]",
      'id = "extra"',
      'paths = ["."]',
      'tests = ["leak"]',
      'checks = ["leak_check"]',
      'gates = ["mutation"]',
    ].join("\n"),
  );
  write(root, "src/new/n.ts", "export const n = 1;\n");
  recordApproval(root);
  const plan = run(args(root, "plan"));
  expect(plan).toMatchObject({
    code: 1,
    json: {
      config_changes_allowed: ["slop-guard.toml"],
      plan: { unmapped: ["src/new/n.ts"] },
      classification: { groups: [{ new_areas: ["extra"] }] },
    },
  });
  expect(plan.json).not.toHaveProperty("approved_additions");
  expect(pick(plan.json)).toEqual(reviewed);
  expect(Object.keys(planOf(plan.json)["areas"] ?? {}).toSorted()).toEqual(["shared", "transport"]);
});

it("lets an added dot path select with needs but never classify, and defers edits", () => {
  const root = project();
  const edited = transport.map((line) =>
    line
      .replace('paths = ["src/http"]', 'paths = ["src/http", ".", "."]')
      .replace('tests = ["filter"]', 'tests = ["filter", "more", "more"]')
      .replace('filter = "expected one"', 'filter = "reworded", later = "new one"')
      .replace('ios = ["old"]', 'ios = ["old", "new"]'),
  );
  write(root, "slop-guard.toml", [...head(), ...edited, ...shared()].join("\n"));
  write(root, "src/new/n.ts", "export const n = 1;\n");
  recordApproval(root);
  const run = capture();
  expect(run(args(root, "plan"))).toMatchObject({
    code: 1,
    json: {
      approved_additions: {
        transport: { paths: ["."], tests: ["more"], regressions: [["later", "new one"]] },
      },
      plan: {
        unmapped: ["src/new/n.ts"],
        areas: { shared: ["required by transport"] },
        regressions: [
          ["filter", "expected one"],
          ["later", "new one"],
        ],
        checks: ["live"],
        gates: ["branches"],
      },
    },
  });
  expect(run(["plan", root, "--base", "HEAD"]).stdout).toContain(
    "approved addition  transport  regressions  later: new one",
  );
  expect(run(args(root, "plan", ["--profile", "ios"]))).toMatchObject({
    code: 1,
    json: { plan: { tests: [], checks: ["old"] } },
  });
  expect(run(args(root, "verify", ["--profile", "ios"])).stdout).toContain("Skipped the runner");
});

it("mentions the skip only when a runner would have run and keeps the flag on verify", () => {
  const root = project();
  write(root, "src/new/theme.css", "body { color: red; }\n");
  const run = capture();
  for (const extra of [[], ["--collect-incomplete"]]) {
    const styled = run(args(root, "verify", extra));
    expect(styled).toMatchObject({ code: 1, json: { plan: { unmapped: ["src/new/theme.css"] } } });
    expect(styled.stdout).not.toContain("Skipped the runner");
    expect(styled.json).not.toHaveProperty("receipt");
  }
  for (const cmd of ["plan", "evidence"])
    expect(run(args(root, cmd, ["--collect-incomplete"])).code).toBe(2);

  const bare = project(
    base
      .split("\n")
      .filter((line) => !line.startsWith("runner ="))
      .join("\n"),
  );
  write(bare, "src/new/n.ts", "export const n = 1;\n");
  const unconfigured = run(args(bare, "verify"));
  expect(unconfigured.stdout).toContain("Configure verification.runner");
  expect(unconfigured.stdout).not.toContain("Skipped the runner");
});

it("fails verify when the runner edits an approved file outside the project", () => {
  const root = project(base, true);
  write(root, "src/http/h.ts", "export const h = 2;\n");
  write(root, "../.github/a", "reviewed edit\n");
  recordApproval(root);
  const run = capture();
  expect(run(args(root, "plan"))).toMatchObject({
    code: 0,
    json: { config_changes_allowed: ["../.github/a"] },
  });
  write(root, "after-run.txt", "../.github/a\n");
  const failed = run(args(root, "verify"));
  expect(failed.code).toBe(1);
  expect(failed.stdout).toContain("Candidate changed during verification. Rerun verify.");
});

it("treats a receipt from before an approved addition as stale", () => {
  const root = project();
  write(root, "src/shared/s.ts", "export const s = 2;\n");
  const run = capture();
  expect(run(args(root, "verify"))).toMatchObject({
    code: 0,
    json: { plan: { tests: ["shared_case"] } },
  });
  const added = [...head(), ...transport, ...shared('["shared_case", "filter"]')].join("\n");
  write(root, "slop-guard.toml", added);
  recordApproval(root);
  const stale = run(args(root, "evidence"));
  expect(stale).toMatchObject({ code: 1, json: { plan: { tests: ["filter", "shared_case"] } } });
  expect(stale.stdout).toContain("Stale evidence");
});

it("names the file the base changed when an approval goes stale", () => {
  const root = project();
  const git = (...argv: string[]) => execFileSync("git", argv, { cwd: root });
  git("branch", "-M", "main");
  git("checkout", "-qb", "feature");
  const added = [...head(), ...transport, ...shared('["shared_case", "filter"]')].join("\n");
  write(root, "slop-guard.toml", added);
  recordApproval(root, "main");
  commit(root);
  const run = capture();
  const main = (cmd: string) => [cmd, root, "--base", "main", "--json"];
  expect(run(main("plan"))).toMatchObject({ code: 0, json: { violations: [] } });
  git("checkout", "-q", "main");
  write(root, "slop-guard.toml", base.replace("min_tests = 2", "min_tests = 3"));
  commit(root);
  git("checkout", "-q", "feature");
  expect(run(main("plan")).stdout).toContain(
    "The base changed slop-guard.toml since this branch diverged.",
  );
});

it("keeps the base mutation scope when an approved policy drops domain paths", () => {
  const root = project(
    [...head(['domain_paths = ["src/domain"]']), ...transport, ...shared()]
      .join("\n")
      .replace('gates = ["branches"]', 'gates = ["mutation"]'),
  );
  write(root, "src/domain/b.ts", "export const add = (a: number, b: number): number => a + b;\n");
  commit(root);
  write(root, "src/http/h.ts", "export const h = 2;\n");
  const mutated = { source: "export const h = 2;\n", mutants: [{ id: "0", status: "Killed" }] };
  write(root, "stryker.fixture.json", JSON.stringify({ files: { "src/http/h.ts": mutated } }));
  const run = capture();
  const missing = "Domain module 'src/domain/b.ts' is missing from Stryker mutation report.";
  expect(run(args(root, "verify")).stdout).toContain(missing);
  const dropped = fs
    .readFileSync(path.join(root, "slop-guard.toml"), "utf8")
    .replace('domain_paths = ["src/domain"]', "domain_paths = []");
  write(root, "slop-guard.toml", dropped);
  recordApproval(root);
  const approved = run(args(root, "verify"));
  expect(approved).toMatchObject({
    code: 1,
    json: { config_changes_allowed: ["slop-guard.toml"] },
  });
  expect(approved.stdout).toContain(missing);
});

it("previews from base policy alone, admits uncertainty, and reports edge-case areas", () => {
  const root = project(base.replace("[ts]", '[ts]\nrequired_version = "===bad"'));
  write(root, "src/new/n.ts", "export const n = 1;\n");
  expect(approvalNotes(root, "HEAD")[0]).toContain(
    "Owner classification needed for 1 file(s) under src/new",
  );
  write(root, "slop-guard.toml", "[ts\n");
  expect(approvalNotes(root, "HEAD")[0]).toContain("Could not determine");
  expect(approvalNotes(root, "missing-ref")).toEqual([]);

  const smoke = project('[ts]\nsource_roots = ["src"]\n[[ts-verification.areas]]\nid = "smoke"\n');
  expect(uncoveredRoots(loadConfig(smoke))).toEqual(["src"]);
  write(smoke, "src/top.ts", "export const top = 1;\n");
  write(smoke, "src/acp/a.ts", "export const acp = 1;\n");
  expect(capture()(args(smoke, "plan"))).toMatchObject({
    code: 1,
    json: { classification: { groups: [{ scope: "src" }, { scope: "src/acp" }] } },
  });

  const proto = project(
    base.replace('id = "shared"', 'id = "__proto__"').replace('["shared"]', '["__proto__"]'),
  );
  write(proto, "src/shared/s.ts", "export const s = 2;\n");
  write(
    proto,
    "slop-guard.toml",
    fs
      .readFileSync(path.join(proto, "slop-guard.toml"), "utf8")
      .replace('tests = ["shared_case"]', 'tests = ["shared_case", "filter"]'),
  );
  recordApproval(proto);
  const run = capture();
  const plan = run(args(proto, "plan"));
  expect(plan.stdout).toContain('"verification_policy_source": "base+approved_additions"');
  expect(plan.stdout).toContain('"__proto__": {\n      "tests": [\n        "filter"');
});
