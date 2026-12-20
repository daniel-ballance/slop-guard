import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { expect, it } from "vitest";
import { loadConfig } from "../src/config.ts";
import { runDoctor, uncoveredRoots } from "../src/doctor.ts";
import { adoptionNotes, initialize } from "../src/init.ts";
import { capture, commit, repo } from "./policy-repo.ts";

const runner = [
  'const fs=require("node:fs"), path=require("node:path");',
  "const out=process.env.SLOP_GUARD_EVIDENCE;",
  'const cases=["filter","new_acp"].map(n=>\'<testcase name="\'+n+\'"/>\').join("");',
  'fs.writeFileSync(path.join(out,"junit.xml"),"<testsuite>"+cases+"</testsuite>");',
  'fs.writeFileSync(path.join(out,"checks.xml"),\'<testsuite><testcase name="live"/></testsuite>\');',
  'const lcov=["src/http/h.ts","src/acp/a.ts"].filter(n=>fs.existsSync(n)).map(n=>"SF:"+n+"\\nDA:1,1\\nend_of_record\\n").join("");',
  'fs.writeFileSync(path.join(out,"coverage.info"),lcov);',
].join("\n");

function policy(transport: string[], baseline = true) {
  return [
    "[ts]",
    'source_roots = ["src"]',
    'test_roots = ["tests"]',
    "[ts-verification]",
    "runner = " + JSON.stringify([process.execPath, "-e", runner]),
    ...(baseline
      ? ["[[ts-verification.areas]]", 'id = "baseline"', 'paths = ["src"]', 'tests = ["filter"]']
      : []),
    "[[ts-verification.areas]]",
    'id = "transport"',
    ...transport,
  ].join("\n");
}

function project(text: string) {
  const root = repo(text);
  for (const dir of ["src/http", "tests"]) fs.mkdirSync(path.join(root, dir), { recursive: true });
  fs.writeFileSync(path.join(root, "src/http/h.ts"), "export const h = 1;\n");
  fs.writeFileSync(
    path.join(root, "tests/h.test.ts"),
    'import { it, expect } from "vitest"; it("filter", () => expect(1).toBe(1)); it("new_acp", () => expect(1).toBe(1));\n',
  );
  commit(root);
  return root;
}

const args = (root: string, cmd: string) => [cmd, root, "--base", "HEAD", "--json"];

it("passes a new directory in one change and applies its mapped area's requirements", () => {
  const root = project(policy(['paths = ["src/http"]', 'tests = ["filter"]', 'checks = ["live"]']));
  expect(uncoveredRoots(loadConfig(root))).toEqual([]);
  fs.mkdirSync(path.join(root, "src/acp"));
  fs.writeFileSync(path.join(root, "src/acp/a.ts"), "export const a = 2;\n");
  fs.writeFileSync(
    path.join(root, "slop-guard.toml"),
    policy([
      'paths = ["src/http", "src/acp"]',
      'tests = ["filter", "new_acp"]',
      'checks = ["live"]',
    ]),
  );
  const run = capture();
  expect(run(args(root, "plan"))).toMatchObject({
    code: 0,
    json: {
      policy_weakenings: [],
      plan: {
        unmapped: [],
        areas: { baseline: ["src/acp/a.ts"], transport: ["src/acp/a.ts"] },
        tests: ["filter", "new_acp"],
        checks: ["live"],
      },
    },
  });
  expect(run(args(root, "verify"))).toMatchObject({
    code: 0,
    json: {
      policy_weakenings: [],
      plan: {
        unmapped: [],
        areas: { baseline: ["src/acp/a.ts"], transport: ["src/acp/a.ts"] },
        tests: ["filter", "new_acp"],
        checks: ["live"],
      },
    },
  });
  expect(run(args(root, "evidence")).code).toBe(0);
});

it("reports source roots that no verification area fully covers", () => {
  const root = project(policy(['paths = ["src/http"]'], false));
  expect(uncoveredRoots(loadConfig(root))).toEqual(["src"]);
  expect(runDoctor(root).uncoveredRoots).toEqual(["src"]);
  const run = capture();
  expect(run(["doctor", root]).stdout).toContain(
    "No verification area covers all of source root src.",
  );
  fs.writeFileSync(path.join(root, "slop-guard.toml"), '[ts]\nsource_roots = ["src"]\n');
  expect(runDoctor(root).uncoveredRoots).toEqual([]);
});

it("initializes a baseline area ahead of the static policy", () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "init-baseline-"));
  try {
    fs.mkdirSync(path.join(root, "src"));
    fs.writeFileSync(path.join(root, "src/a.ts"), "export const a = 1;\n");
    const actions = initialize(root);
    const file = path.join(root, "slop-guard.toml");
    const text = fs.readFileSync(file, "utf8");
    expect(text.indexOf("[[ts-verification.areas]]")).toBeLessThan(text.indexOf("[ts]"));
    expect(adoptionNotes(root, actions).join(" ")).toContain(
      "A baseline verification area covers existing roots",
    );
    fs.appendFileSync(file, 'domain_paths = ["src/domain"]\n');
    const config = loadConfig(root);
    expect(config.verification.areas.map((area) => [area.id, area.paths])).toEqual([
      ["baseline", ["src"]],
    ]);
    expect(uncoveredRoots(config)).toEqual([]);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});
