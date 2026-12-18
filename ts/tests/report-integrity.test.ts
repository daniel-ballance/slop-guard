import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { evaluateJunitXml, main } from "../src/index.ts";

let dir: string;
function file(name: string, body: string) {
  const f = path.join(dir, name);
  fs.mkdirSync(path.dirname(f), { recursive: true });
  fs.writeFileSync(f, body);
  return f;
}
function check(...args: string[]) {
  return main(["check", dir, "--json", ...args]);
}
beforeEach(() => {
  dir = fs.mkdtempSync(path.join(os.tmpdir(), "sg-reports-"));
  file("src/a.ts", "export const a=1;");
  vi.spyOn(console, "log").mockImplementation(() => {});
  vi.spyOn(console, "error").mockImplementation(() => {});
});
afterEach(() => {
  vi.restoreAllMocks();
  fs.rmSync(dir, { recursive: true, force: true });
});

it("gates repeated reports individually, pairs floors and rejects orphan and duplicate options", () => {
  const ok = file("a.xml", '<testsuite><testcase name="a"/></testsuite>');
  fs.linkSync(ok, path.join(dir, "alias"));
  file("b.xml", '<testsuite><testcase name="b"/><testcase name="c"/></testsuite>');
  const both = ["--junit", "a.xml", "--junit", "b.xml"];
  expect(check(...both)).toBe(0);
  expect(console.log).toHaveBeenCalledWith(expect.stringContaining('"junit_reports"'));
  expect(check(...both, "--min-tests", "1", "--min-tests", "2")).toBe(0);
  expect(check(...both, "--min-tests", "2", "--min-tests", "1")).toBe(1);
  for (const bad of [
    ["--min-tests", "1"],
    ["--stryker-min-score", "1"],
    ["--junit", ""],
    ["--junit", "missing", ...both],
    [...both, "--min-tests", "1"],
    [...both, "--junit", "alias"],
    ["--stryker-report", "a", "--stryker-report", "b"],
  ])
    expect(check(...bad)).toBe(2);
  file("a.xml", '<testsuite><testcase name="a"><failure/></testcase></testsuite>');
  expect(check(...both)).toBe(1);
});
it("uses real Node direct-child counts, catches failed parents and file placeholders", () => {
  for (const [code, status, gate] of [
    [
      'describe("outer",()=>describe("middle",()=>describe("inner",()=>{it("x",()=>{});it("y",()=>{})})))',
      0,
      0,
    ],
    ['test("outer",async t=>{await t.test("inner",()=>{});throw Error()})', 1, 1],
    ["process.exit(0)", 0, 1],
    ["", 0, 1],
  ] as const) {
    file("tests/r.test.mjs", 'import {describe,it,test} from "node:test";' + code);
    const run = spawnSync(
      process.execPath,
      ["--test", "--test-reporter=junit", "--test-reporter-destination=r.xml", "tests/r.test.mjs"],
      { cwd: dir },
    );
    expect(run.status).toBe(status);
    expect(check("--junit", "r.xml")).toBe(gate);
    expect(check("--junit", "r.xml", "--min-tests", "3")).toBe(1);
  }
});
it("rejects nonpassing outcomes, nested cases, alias duplicates and contradictory exit status", () => {
  for (const content of [
    '<testcase name="a"/>',
    '<testsuite><skipped/><testcase name="x"/></testsuite>',
    ...['status="ski&#112;ped"', 'status="aborted"', 'disabled="true"'].map(
      (attr) => '<testsuite><testcase name="x" ' + attr + "/></testsuite>",
    ),
    ...["<pending/>", "<todo/>", '<testcase name="b"><failure/></testcase>'].map(
      (child) => '<testsuite><testcase name="a">' + child + "</testcase></testsuite>",
    ),
    "<testsuites>" +
      ["./a.ts", "a.ts"]
        .map((f) => '<testsuite name="x"><testcase file="' + f + '" name="a"/></testsuite>')
        .join("") +
      "</testsuites>",
    '<testsuite exitCode="1"><testcase name="a"/></testsuite>',
  ]) {
    expect(evaluateJunitXml(file("result.xml", content), 1).findings).not.toHaveLength(0);
  }
});
it("validates claimed test files and warns when reports predate tests", () => {
  file("tests/r.ts", "export {}");
  const f = file("r.xml", '<testsuite><testcase name="a" file="tests/r.ts"/></testsuite>');
  fs.utimesSync(f, 0, 0);
  expect(check("--junit", f)).toBe(0);
  expect(console.error).toHaveBeenCalledWith(expect.stringContaining("older"));
  file("r.xml", '<testsuite><testcase name="a" file="src/a.ts"/></testsuite>');
  expect(check("--junit", f)).toBe(1);
});

it("checks JS domain coverage, snapshots, inventory, mutant IDs and canonical aliases", () => {
  file("slop-guard.toml", '[ts]\ndomain_paths=["src/d.js"]\nallowed_js_paths=["src/d.js"]');
  const source = "export const a=1;";
  const good = { source, mutants: [{ id: "1", status: "Killed" }] };
  const absolute = file("src/d.js", source);
  const gate = (files: Record<string, unknown>) =>
    check("--stryker-report", file("m.json", JSON.stringify({ files })));
  expect(gate({ [absolute]: good })).toBe(0);
  expect(gate({ "src/a.ts": good })).toBe(1);
  expect(
    gate({
      "src/d.js": { source, mutants: [{ id: "d", status: "Survived" }] },
      "src/a.ts": {
        source,
        mutants: Array.from({ length: 10 }, (_, i) => ({ id: String(i), status: "Killed" })),
      },
    }),
  ).toBe(1);
  for (const item of [
    { mutants: good.mutants },
    { source, mutants: [{ status: "Killed" }] },
    { source, mutants: [...good.mutants, ...good.mutants] },
  ])
    expect(gate({ "src/d.js": item })).toBe(1);
  file("other.ts", source);
  for (const key of ["./src/d.js", "src\\d.js", "/src/a.ts", "src/ghost.ts", "other.ts"])
    expect(
      gate({ "src/d.js": good, [key]: { source, mutants: [{ id: "2", status: "Killed" }] } }),
    ).toBe(1);
});

it("reconciles Node pass, tests, headers and counted cases exactly", () => {
  for (const [tests, pass, header] of [
    [2, 1, 1],
    [2, 2, 1],
    [1, 0, 1],
    [1, 1, 2],
    [1, 1, 1],
  ]) {
    const xml =
      '<testsuites><testsuite tests="' +
      String(header) +
      '"><testcase name="one"/></testsuite><!-- tests ' +
      String(tests) +
      " --><!-- pass " +
      String(pass) +
      " --><!-- fail 0 --></testsuites>";
    expect(evaluateJunitXml(file("node.xml", xml), 1).findings.length === 0).toBe(
      tests === 1 && pass === 1 && header === 1,
    );
  }
});

it("allows pytest subtest header surplus only with named cases and keeps the floor exact", () => {
  const xml = '<testsuite name="pytest" tests="3"><testcase name="one"/></testsuite>';
  expect(evaluateJunitXml(file("pytest.xml", xml), 1).findings).toEqual([]);
  expect(evaluateJunitXml(file("pytest.xml", xml), 2).findings.length).toBeGreaterThan(0);
  expect(
    evaluateJunitXml(file("empty.xml", '<testsuite name="pytest" tests="3"/>'), 1).findings.length,
  ).toBeGreaterThan(0);
});

it("accepts canonical absolute Stryker paths when the check root is a symlink", () => {
  const source = "export const a=1;";
  const link = path.join(dir, "alias");
  fs.symlinkSync(dir, link);
  const report = file(
    "m.json",
    JSON.stringify({
      files: { [path.join(dir, "src/a.ts")]: { source, mutants: [{ id: "1", status: "Killed" }] } },
    }),
  );
  expect(main(["check", link, "--stryker-report", report])).toBe(0);
});

it("scores a root-relative Stryker report for one workspace domain file", () => {
  const target = "packages/todo/extensions/todo/src/list.ts";
  const source = "export const items=[];";
  file(target, source);
  file("package.json", '{"workspaces":["packages/*"]}');
  file("packages/todo/package.json", '{"name":"todo"}');
  file("slop-guard.toml", '[ts]\ndomain_paths=["' + target + '"]');
  const mutants = Array.from({ length: 509 }, (_, i) => ({
    id: String(i),
    status: i < 452 ? "Killed" : "Survived",
  }));
  const report = file(
    "m.json",
    JSON.stringify({ config: { mutate: [target] }, files: { [target]: { source, mutants } } }),
  );
  for (const floor of ["0.88", "0.95"])
    expect(check("--stryker-report", report, "--stryker-min-score", floor)).toBe(
      floor === "0.88" ? 0 : 1,
    );
});
