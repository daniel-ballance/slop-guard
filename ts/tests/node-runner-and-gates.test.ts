import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import {
  evaluateJunitXml,
  evaluateStrykerReport,
  loadConfig,
  parseConfigText,
  scanWorkingTree,
} from "../src/index.ts";

const tempDirs: string[] = [];

function makeTempDir(prefix: string): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), prefix));
  tempDirs.push(dir);
  return dir;
}

function writeFiles(root: string, files: Readonly<Record<string, string>>): void {
  for (const [rel, content] of Object.entries(files)) {
    const abs = path.join(root, rel);
    fs.mkdirSync(path.dirname(abs), { recursive: true });
    fs.writeFileSync(abs, content, "utf8");
  }
}

afterEach(() => {
  while (tempDirs.length > 0) {
    const dir = tempDirs.pop();
    if (dir !== undefined) {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  }
});

describe("node:test integrity checks, JUnit Node runner parity, and Stryker anti-padding", () => {
  it("catches node:test default-import skips, ctx.todo, subtest skips, dynamic options, and prod node:test coupling", () => {
    const root = makeTempDir("sg-ts-node-test-");
    writeFiles(root, {
      "slop-guard.toml": '[ts]\nsource_roots = ["src", "shared"]\ntest_roots = ["test"]\n',
      "src/prod-node-test.ts": [
        'import { test } from "node:test";',
        "export const inTest = Boolean(process.env.NODE_TEST_CONTEXT);",
        "export const keep = test;",
      ].join("\n"),
      "shared/host.ts": "export const host = 'cli';\n",
      "shared/copies.json": '{"host.ts":[]}\n',
      "test/default-import.test.ts": [
        'import spec from "node:test";',
        'spec.skip("s1", () => {});',
        'spec("s2", { skip: true }, () => {});',
        'spec("s3", (t) => { t.skip(); });',
        'spec("s4", (t) => { t.todo("later"); });',
        'spec("s5", ({ todo }) => { todo(); });',
        'spec("s6", async (t) => { await t.test("sub", { skip: "reason" }, () => {}); });',
        'spec("s7", async (t) => { await t.test.skip("sub2", () => {}); });',
        'spec("s8", async (t) => { await t.test("sub3", (st) => { st.skip(); }); });',
        'spec("s9", { skip: process.platform === "win32" }, () => {});',
        'spec("s10", { todo: Boolean(1) }, () => {});',
        'spec("ok-false", { skip: false, todo: undefined }, () => {});',
      ].join("\n"),
      "test/manifest-read.test.ts": [
        'import fs from "node:fs";',
        'import path from "node:path";',
        'const manifest = fs.readFileSync(path.join(root, "shared/copies.json"), "utf8");',
        'const scraped = fs.readFileSync(path.join(root, "shared/host.ts"), "utf8");',
        "export const keep = [manifest, scraped];",
      ].join("\n"),
    });

    const report = scanWorkingTree(root, loadConfig(root));
    const prodHits = report.findings.filter(
      (f) => f.path === "src/prod-node-test.ts" && f.rule === "no-test-detection-in-src",
    );
    expect(prodHits).toHaveLength(2);

    const skipLines = report.findings
      .filter(
        (f) => f.path === "test/default-import.test.ts" && f.rule === "no-unapproved-test-skip",
      )
      .map((f) => f.line);
    expect(skipLines).toEqual([2, 3, 4, 5, 6, 7, 8, 9, 10, 11]);

    const scrapeHits = report.findings.filter(
      (f) => f.path === "test/manifest-read.test.ts" && f.rule === "no-source-scraping-tests",
    );
    expect(scrapeHits).toHaveLength(1);
    expect(scrapeHits[0]?.line).toBe(4);
  });

  it("accepts multi-file Node JUnit XML with shared test names while rejecting unnamed, disabled, todo, and cancelled cases", () => {
    const dir = makeTempDir("sg-ts-node-junit-");
    writeFiles(dir, {
      "node-multi.xml": [
        '<?xml version="1.0" encoding="utf-8"?>',
        "<testsuites>",
        '  <testcase name="validates input" time="0.001" classname="test" file="/repo/a.test.ts"/>',
        '  <testcase name="validates input" time="0.001" classname="test" file="/repo/b.test.ts"/>',
        '  <testsuite name="nested" tests="1" failures="0" errors="0" skipped="0" disabled="0">',
        '    <testcase name="sub" time="0.001" classname="nested" file="/repo/a.test.ts"/>',
        "  </testsuite>",
        "</testsuites>",
      ].join("\n"),
      "dup-same-file.xml": [
        "<testsuites>",
        '  <testcase name="same" classname="test" file="/repo/a.test.ts"/>',
        '  <testcase name="same" classname="test" file="/repo/a.test.ts"/>',
        "</testsuites>",
      ].join("\n"),
      "unnamed.xml":
        '<testsuites><testsuite tests="2"><testcase/><testcase/></testsuite></testsuites>',
      "disabled-suite.xml":
        '<testsuites><testsuite tests="1" disabled="1" failures="0" errors="0" skipped="0"><testcase name="a"/></testsuite></testsuites>',
      "todo-status.xml":
        '<testsuites><testsuite tests="1"><testcase name="a" status="todo"/></testsuite></testsuites>',
      "cancelled.xml":
        '<testsuites><testsuite tests="1"><testcase name="a"><cancelled/></testcase></testsuite></testsuites>',
    });

    const multiRes = evaluateJunitXml(path.join(dir, "node-multi.xml"), 3);
    expect(multiRes.findings).toHaveLength(0);
    expect(multiRes.summary.executedCases).toBe(3);

    for (const bad of [
      "dup-same-file.xml",
      "unnamed.xml",
      "disabled-suite.xml",
      "todo-status.xml",
      "cancelled.xml",
    ]) {
      const res = evaluateJunitXml(path.join(dir, bad), 1);
      expect({ bad, rejected: res.findings.length > 0 }).toEqual({ bad, rejected: true });
    }
  });

  it("blocks Stryker domain score padding via non-domain files, path traversal, and non-existent reported sources", () => {
    const dir = makeTempDir("sg-ts-stryker-pad-");
    writeFiles(dir, {
      "src/domain/core.ts": "export const add = (a: number, b: number): number => a + b;\n",
      "src/other.ts": "export const id = (x: number): number => x;\n",
    });
    const cfg = parseConfigText('[ts]\ndomain_paths = ["src/domain"]\n', { repoRoot: dir });

    const paddedPath = path.join(dir, "padded.json");
    fs.writeFileSync(
      paddedPath,
      JSON.stringify({
        files: {
          "src/domain/core.ts": {
            source: "export const add = (a: number, b: number): number => a + b;\n",
            mutants: [
              { id: "0", status: "Killed" },
              { id: "1", status: "Survived" },
              { id: "2", status: "Survived" },
            ],
          },
          "src/other.ts": {
            source: "export const id = (x: number): number => x;\n",
            mutants: Array.from({ length: 20 }, (_, i) => ({
              id: "extra" + String(i),
              status: "Killed",
            })),
          },
        },
      }),
      "utf8",
    );
    const paddedRes = evaluateStrykerReport(
      paddedPath,
      0.8,
      cfg,
      ["src/domain/core.ts", "src/other.ts"],
      dir,
    );
    expect(paddedRes.findings.some((f) => f.message.includes("Domain-scoped mutation score"))).toBe(
      true,
    );

    const ghostPath = path.join(dir, "ghost.json");
    fs.writeFileSync(
      ghostPath,
      JSON.stringify({
        files: {
          "src/domain/core.ts": {
            source: "export const add = (a: number, b: number): number => a + b;\n",
            mutants: [{ id: "4", status: "Killed" }],
          },
          "src/ghost.ts": {
            source: "export const ghost = 1;\n",
            mutants: [{ id: "5", status: "Killed" }],
          },
        },
      }),
      "utf8",
    );
    const ghostRes = evaluateStrykerReport(
      ghostPath,
      0.8,
      cfg,
      ["src/domain/core.ts", "src/other.ts"],
      dir,
    );
    expect(
      ghostRes.findings.some((f) => f.message.includes("non-existent working tree file")),
    ).toBe(true);

    const traversalPath = path.join(dir, "traversal.json");
    fs.writeFileSync(
      traversalPath,
      JSON.stringify({
        files: {
          "../outside.ts": { mutants: [{ id: "6", status: "Killed" }] },
        },
      }),
      "utf8",
    );
    const traversalRes = evaluateStrykerReport(traversalPath, 0.8, cfg, [], dir);
    expect(traversalRes.findings.some((f) => f.message.includes("path traversal"))).toBe(true);
  });
});

it.each(["flat", "nested", "concurrent", "subtests", "deep", "mixed"])(
  "accepts genuine Node 26 %s reports",
  (name) => {
    expect(
      evaluateJunitXml(path.join(import.meta.dirname, "fixtures/node26", name + ".xml"), 1)
        .findings,
    ).toEqual([]);
  },
);
it.each(["skip", "todo", "failure", "load", "empty"])(
  "rejects genuine Node 26 %s reports",
  (name) => {
    expect(
      evaluateJunitXml(path.join(import.meta.dirname, "fixtures/node26", name + ".xml"), 1).findings
        .length,
    ).toBeGreaterThan(0);
  },
);
it("rejects contradictory Node test and suite totals", () => {
  const dir = makeTempDir("sg-ts-suite-");
  for (const [tests, suites] of [
    [1, 1],
    [2, 0],
    [0, 1],
  ]) {
    writeFiles(dir, {
      "counts.xml": `<testsuites><testcase name="one"/><!-- tests ${tests} --><!-- suites ${suites} --><!-- pass ${tests} --></testsuites>`,
    });
    expect(evaluateJunitXml(path.join(dir, "counts.xml"), 1).findings.length).toBeGreaterThan(0);
  }
});
