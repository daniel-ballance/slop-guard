import fs from "node:fs";
import path from "node:path";
import { expect, it } from "vitest";
import { capture, commit, recordApproval, repo } from "./policy-repo.ts";

const runner = [
  'const fs=require("node:fs"), path=require("node:path");',
  'fs.writeFileSync("ran.marker","x");',
  "const out=process.env.SLOP_GUARD_EVIDENCE;",
  "const cases=process.argv.slice(1).map(n=>'<testcase name=\"'+n+'\"/>').join(\"\");",
  'fs.writeFileSync(path.join(out,"junit.xml"),"<testsuite>"+cases+"</testsuite>");',
  'fs.writeFileSync(path.join(out,"checks.xml"),\'<testsuite><testcase name="live"/></testsuite>\');',
  'const lcov=["src/http/h.ts","src/acp/a.ts"].filter(n=>fs.existsSync(n)).map(n=>"SF:"+n+"\\nDA:1,1\\nend_of_record\\n").join("");',
  'fs.writeFileSync(path.join(out,"coverage.info"),lcov);',
].join("\n");

function policy(area: string[], cases = ["filter"], more: string[] = []) {
  return [
    "[ts]",
    'source_roots = ["src"]',
    'test_roots = ["tests"]',
    "[ts-verification]",
    "runner = " + JSON.stringify([process.execPath, "-e", runner, ...cases]),
    "[[ts-verification.areas]]",
    'id = "transport"',
    ...area,
    ...more,
  ].join("\n");
}

const baseArea = ['paths = ["src/http"]', 'tests = ["filter"]'];

function project(cases = ["filter"]) {
  const root = repo(policy(baseArea, cases));
  for (const dir of ["src/http", "tests"]) fs.mkdirSync(path.join(root, dir), { recursive: true });
  fs.writeFileSync(path.join(root, ".gitignore"), "ran.marker\n");
  fs.writeFileSync(path.join(root, "src/http/h.ts"), "export const h = 1;\n");
  fs.writeFileSync(
    path.join(root, "tests/h.test.ts"),
    'import { it, expect } from "vitest"; it("filter", () => expect(1).toBe(1)); it("new_acp", () => expect(1).toBe(1));\n',
  );
  commit(root);
  return root;
}

function addAcp(root: string, text?: string) {
  fs.mkdirSync(path.join(root, "src/acp"));
  fs.writeFileSync(path.join(root, "src/acp/a.ts"), "export const a = 2;\n");
  if (text !== undefined) fs.writeFileSync(path.join(root, "slop-guard.toml"), text);
}

const args = (root: string, cmd: string, extra: string[] = []) => [
  cmd,
  root,
  "--base",
  "HEAD",
  "--json",
  ...extra,
];

it("keeps classification with the base policy after the candidate mapping is approved", () => {
  const root = project();
  addAcp(root, policy(['paths = ["src/acp", "src/http"]', 'tests = ["filter"]']));
  const run = capture();
  const preview = run(["approve", root, "--base", "HEAD"]);
  expect(preview.code).toBe(2);
  expect(preview.stdout).toContain("Owner classification needed for 1 file(s) under src/acp");
  expect(preview.stdout).toContain("Approving this diff does not classify these files.");
  recordApproval(root);

  for (const extra of [[], ["--full"]]) {
    expect(run(args(root, "plan", extra))).toMatchObject({
      code: 1,
      json: {
        config_changes_allowed: ["slop-guard.toml"],
        approved_additions: { transport: { paths: ["src/acp"] } },
        plan: { unmapped: ["src/acp/a.ts"], areas: { transport: ["src/acp/a.ts"] } },
        classification: {
          groups: [
            {
              scope: "src/acp",
              status: "candidate_only",
              files: ["src/acp/a.ts"],
              candidate_areas: ["transport"],
              new_areas: [],
            },
          ],
        },
        missing: expect.arrayContaining([
          expect.stringContaining("The candidate maps them to transport"),
        ]),
      },
    });
  }

  const blocked = run(args(root, "verify"));
  expect(blocked.code).toBe(1);
  expect(blocked.stdout).toContain("Skipped the runner");
  expect(blocked.json).not.toHaveProperty("receipt");
  expect(fs.existsSync(path.join(root, "ran.marker"))).toBe(false);

  const collected = run(args(root, "verify", ["--collect-incomplete"]));
  expect(collected.code).toBe(1);
  expect(collected.stdout).not.toContain("Skipped the runner");
  expect(fs.existsSync(path.join(root, "ran.marker"))).toBe(true);
  expect(collected.json).toMatchObject({ observed: { junit: { cases: ["filter"] } } });
});

it("reports an absent mapping and a new candidate area without selecting it", () => {
  const root = project();
  addAcp(root);
  const run = capture();
  const absent = run(args(root, "plan"));
  expect(absent).toMatchObject({
    code: 1,
    json: { classification: { groups: [{ scope: "src/acp", status: "absent", new_areas: [] }] } },
  });
  expect(absent.stdout).not.toContain("The candidate maps");
  fs.writeFileSync(path.join(root, "slop-guard.toml"), policy(baseArea) + "\nunknown_key = 1\n");
  expect(run(args(root, "plan"))).toMatchObject({
    code: 1,
    json: { classification: { groups: [{ scope: "src/acp", status: "absent" }] } },
  });

  fs.writeFileSync(
    path.join(root, "slop-guard.toml"),
    policy(
      baseArea,
      ["filter"],
      ["[[ts-verification.areas]]", 'id = "hollow"', 'paths = ["src/acp"]'],
    ),
  );
  recordApproval(root);
  const hollow = run(args(root, "plan"));
  expect(hollow).toMatchObject({
    code: 1,
    json: {
      plan: { unmapped: ["src/acp/a.ts"] },
      classification: { groups: [{ candidate_areas: ["hollow"], new_areas: ["hollow"] }] },
    },
  });
  expect(hollow.json).not.toHaveProperty("approved_additions");
  expect(hollow.json).not.toHaveProperty("plan.areas.hollow");
});

it("applies approved additions to base areas now and ignores every other candidate change", () => {
  const root = project();
  fs.writeFileSync(path.join(root, "src/http/h.ts"), "export const h = 2;\n");
  const candidate = [
    'paths = ["src/acp"]',
    'tests = ["new_acp"]',
    'checks = ["live"]',
    'gates = ["branches"]',
    'regressions = { new_acp = "expected one" }',
  ];
  fs.writeFileSync(path.join(root, "slop-guard.toml"), policy(candidate, ["new_acp"]));
  const run = capture();
  const unapproved = run(args(root, "plan"));
  expect(unapproved).toMatchObject({ code: 1, json: { plan: { tests: ["filter"] } } });
  expect(unapproved.json).not.toHaveProperty("approved_additions");

  recordApproval(root);
  expect(run(args(root, "plan"))).toMatchObject({
    code: 0,
    json: {
      verification_policy_source: "base+approved_additions",
      approved_additions: {
        transport: {
          paths: ["src/acp"],
          tests: ["new_acp"],
          checks: ["live"],
          gates: ["branches"],
          regressions: [["new_acp", "expected one"]],
        },
      },
      plan: {
        tests: ["filter", "new_acp"],
        checks: ["live"],
        gates: ["branches"],
        runner: [process.execPath, "-e", runner, "filter"],
        areas: { transport: ["src/http/h.ts"] },
      },
    },
  });
  expect(run(["plan", root, "--base", "HEAD"]).stdout).toContain(
    "approved addition  transport  tests  new_acp",
  );
  const failed = run(args(root, "verify"));
  expect(failed.code).toBe(1);
  expect(failed.stdout).toContain("Expected exactly one junit case named new_acp");
});

it("passes an approved added test once the base runner reports it", () => {
  const root = project(["filter", "new_acp"]);
  fs.writeFileSync(path.join(root, "src/http/h.ts"), "export const h = 2;\n");
  fs.writeFileSync(
    path.join(root, "slop-guard.toml"),
    policy(['paths = ["src/http"]', 'tests = ["filter", "new_acp"]'], ["filter", "new_acp"]),
  );
  recordApproval(root);
  const run = capture();
  expect(run(args(root, "verify"))).toMatchObject({
    code: 0,
    json: {
      plan: { tests: ["filter", "new_acp"] },
      observed: { junit: { cases: ["filter", "new_acp"] } },
    },
  });
  expect(run(args(root, "evidence")).code).toBe(0);
});
