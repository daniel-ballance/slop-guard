import fs from "node:fs";
import path from "node:path";
import { expect, it } from "vitest";
import { capture, commit, repo } from "./policy-repo.ts";
import { parseVerification } from "../src/verification-policy.ts";

const portableRunner = [
  'const fs=require("node:fs"), path=require("node:path");',
  "const plan=JSON.parse(process.env.SLOP_GUARD_PLAN);",
  "const out=process.env.SLOP_GUARD_EVIDENCE;",
  'if (plan.reports.includes("junit.xml")) fs.writeFileSync(path.join(out,"junit.xml"),\'<testsuite><testcase name="unit_case"/></testsuite>\');',
  'if (plan.reports.includes("checks.xml")) { const cases=plan.checks.map(n=>\'<testcase name="\'+n+\'"/>\').join(""); fs.writeFileSync(path.join(out,"checks.xml"),"<testsuite>"+cases+"</testsuite>"); }',
  'if (plan.reports.includes("coverage.info")) fs.writeFileSync(path.join(out,"coverage.info"),"SF:src/ui/app.ts\\nDA:1,1\\nend_of_record\\n");',
].join("\n");

const iosRunner = [
  'const fs=require("node:fs"), path=require("node:path");',
  "const plan=JSON.parse(process.env.SLOP_GUARD_PLAN);",
  "const cases=plan.checks.map(n=>'<testcase name=\"'+n+'\"/>').join(\"\");",
  'fs.writeFileSync(path.join(process.env.SLOP_GUARD_EVIDENCE,"checks.xml"),"<testsuite>"+cases+"</testsuite>");',
].join("\n");

function project(overrideIos = iosRunner) {
  const root = repo(
    [
      "[ts]",
      'source_roots = ["src"]',
      'test_roots = ["tests"]',
      "[ts-verification]",
      "runner = " + JSON.stringify([process.execPath, "-e", portableRunner]),
      "[ts-verification.profiles.ios]",
      "runner = " + JSON.stringify([process.execPath, "-e", overrideIos]),
      "[ts-verification.profiles.inherit_default]",
      "[[ts-verification.areas]]",
      'id = "ui"',
      'paths = ["src/ui"]',
      'needs = ["shared"]',
      'tests = ["unit_case"]',
      'checks = ["responsive-dialogs"]',
      'scenarios = ["Verify mobile composer stays above virtual keyboard"]',
      'profile_checks = { ios = ["ios-sim-keyboard"], inherit_default = ["inherited-check"] }',
      "[[ts-verification.areas]]",
      'id = "shared"',
      'paths = ["src/shared"]',
      'scenarios = ["Verify shared state survives reload"]',
      "[[ts-verification.areas]]",
      'id = "core"',
      'paths = ["src/core"]',
      'tests = ["unit_case"]',
    ].join("\n"),
  );
  for (const dir of ["src/ui", "src/shared", "src/core", "src/unmapped", "tests"])
    fs.mkdirSync(path.join(root, dir), { recursive: true });
  fs.writeFileSync(path.join(root, "src/ui/app.ts"), "export const ui = 1;\n");
  fs.writeFileSync(path.join(root, "src/ui/mobile.css"), "body { color: black; }\n");
  fs.writeFileSync(path.join(root, "src/shared/state.ts"), "export const state = 1;\n");
  fs.writeFileSync(path.join(root, "src/core/engine.ts"), "export const engine = 1;\n");
  fs.writeFileSync(
    path.join(root, "tests/app.test.ts"),
    'import { it, expect } from "vitest"; it("unit_case", () => expect(1).toBe(1));\n',
  );
  commit(root);
  return root;
}

function args(root: string, cmd: string, extra: string[] = []) {
  return [cmd, root, "--base", "HEAD", "--json", ...extra];
}

it("surfaces scenarios and available profiles and keeps default and profile receipts separate", () => {
  const root = project();
  fs.writeFileSync(path.join(root, "src/ui/app.ts"), "export const ui = 2;\n");
  const run = capture();
  const planned = run(args(root, "plan"));
  expect(planned).toMatchObject({
    code: 0,
    json: {
      plan: {
        checks: ["responsive-dialogs"],
        scenarios: [
          "Verify mobile composer stays above virtual keyboard",
          "Verify shared state survives reload",
        ],
        available_profiles: {
          inherit_default: ["inherited-check"],
          ios: ["ios-sim-keyboard"],
        },
      },
    },
  });
  expect(planned.json).not.toHaveProperty("plan.profile");

  const text = run(["plan", root, "--base", "HEAD"]).stdout;
  expect(text).toContain("scenario  Verify mobile composer stays above virtual keyboard");
  expect(text).toContain("profile ios  ios-sim-keyboard");

  const defaultVerify = run(args(root, "verify"));
  const iosVerify = run(args(root, "verify", ["--profile", "ios"]));
  expect(defaultVerify.code).toBe(0);
  expect(iosVerify).toMatchObject({
    code: 0,
    json: {
      plan: {
        profile: "ios",
        reports: ["checks.xml"],
        checks: ["ios-sim-keyboard"],
        lines: {},
      },
      observed: { checks: { cases: ["ios-sim-keyboard"] } },
    },
  });
  expect(iosVerify.json).toMatchObject({ receipt: expect.stringContaining("-ios.json") });
  expect(run(["plan", root, "--base", "HEAD", "--profile", "ios"]).stdout).toContain("profile ios");
  expect(run(args(root, "evidence")).code).toBe(0);
  expect(run(args(root, "evidence", ["--profile", "ios"])).code).toBe(0);

  const inherited = run(args(root, "verify", ["--profile", "inherit_default"]));
  expect(inherited).toMatchObject({
    code: 0,
    json: {
      plan: { runner: [process.execPath, "-e", portableRunner] },
      observed: { checks: { cases: ["inherited-check"] } },
    },
  });
});

it("skips profile runner when no profile checks match and runs all on --full", () => {
  const root = project();
  fs.writeFileSync(path.join(root, "src/core/engine.ts"), "export const engine = 2;\n");
  const run = capture();
  const unmatched = run(args(root, "verify", ["--profile", "ios"]));
  expect(unmatched).toMatchObject({
    code: 0,
    json: { plan: { profile: "ios", reports: [] } },
  });
  expect(unmatched.json).not.toHaveProperty("receipt");

  const full = run(args(root, "verify", ["--profile", "ios", "--full"]));
  expect(full).toMatchObject({
    code: 0,
    json: {
      plan: { full: true, profile: "ios", checks: ["ios-sim-keyboard"] },
      observed: { checks: { cases: ["ios-sim-keyboard"] } },
    },
  });
});

it("rejects unknown, duplicate, or failing profiles and unconfigured profile requests", () => {
  const root = project(iosRunner.replace("plan.checks", '["wrong"]'));
  fs.writeFileSync(path.join(root, "src/ui/app.ts"), "export const ui = 2;\n");
  const run = capture();
  expect(run(args(root, "plan", ["--profile", "missing"]))).toMatchObject({
    code: 2,
    json: { error_code: "invalid_input", error: expect.stringContaining("ios") },
  });
  expect(
    run(args(root, "plan", ["--profile", "ios", "--profile", "inherit_default"])),
  ).toMatchObject({
    code: 2,
    json: { error: expect.stringContaining("at most one --profile") },
  });
  expect(run(args(root, "verify", ["--profile", "ios"]))).toMatchObject({
    code: 1,
    json: { missing: [expect.stringContaining("ios-sim-keyboard")] },
  });

  const plain = repo("[ts]\n");
  expect(run(args(plain, "plan", ["--profile", "ios"]))).toMatchObject({
    code: 2,
    json: { error: expect.stringContaining("none") },
  });
});

it.each([
  { areas: [{ id: "x", scenarios: "not an array" }] },
  { areas: [{ id: "x", scenarios: [""] }] },
  { areas: [{ id: "x", profile_checks: { "bad..name": ["c"] } }] },
  { areas: [{ id: "x", profile_checks: { "has space": ["c"] } }] },
  { areas: [{ id: "x", profile_checks: { ios: [] } }] },
  { profiles: { ios: { unknown: ["x"] } } },
  { profiles: { "../bad": { runner: ["echo"] } } },
])("rejects invalid profile or scenario policy %j", (data) => {
  expect(() => parseVerification(data)).toThrow(/verification/i);
});

it("requires area mapping for UI assets without demanding LCOV counters", () => {
  const root = project();
  fs.writeFileSync(path.join(root, "src/ui/mobile.css"), "body { color: blue; }\n");
  const run = capture();
  const mapped = run(args(root, "verify"));
  expect(mapped.json).toMatchObject({
    plan: {
      unmapped: [],
      lines: {},
      reports: ["checks.xml", "junit.xml"],
    },
  });

  fs.writeFileSync(path.join(root, "src/unmapped/theme.css"), "body { color: red; }\n");
  const blocked = run(args(root, "plan"));
  expect(blocked).toMatchObject({
    code: 1,
    json: {
      plan: { unmapped: ["src/unmapped/theme.css"] },
      missing: expect.arrayContaining([expect.stringContaining("Unmapped production file(s)")]),
    },
  });
});
