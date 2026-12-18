import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { evaluateJunitXml, evaluateStrykerReport, parseConfigText } from "../src/index.ts";

const tempDirs: string[] = [];

function writeTempFile(name: string, content: string): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "sg-ts-gates-"));
  tempDirs.push(dir);
  const full = path.join(dir, name);
  fs.writeFileSync(full, content, "utf8");
  return full;
}

afterEach(() => {
  while (tempDirs.length > 0) {
    const dir = tempDirs.pop();
    if (dir !== undefined) {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  }
});

describe("structural JUnit XML and Stryker JSON gates", () => {
  it("passes valid JUnit XML and catches hidden skipped cases, inconsistent counts, and DOCTYPE entities", () => {
    const valid = writeTempFile(
      "valid.xml",
      `<testsuites><testsuite name="unit" tests="2"><testcase name="a"/><testcase name="b"/></testsuite></testsuites>`,
    );
    const validRes = evaluateJunitXml(valid, 2);
    expect(validRes.findings).toHaveLength(0);
    expect(validRes.summary.executedCases).toBe(2);

    const forged = writeTempFile(
      "forged.xml",
      `<testsuites><testsuite name="unit" tests="100"><testcase name="a"><skipped/></testcase></testsuite></testsuites>`,
    );
    const forgedRes = evaluateJunitXml(forged, 1);
    expect(forgedRes.findings.length).toBeGreaterThanOrEqual(2);
    expect(forgedRes.summary.skippedCases).toBe(1);

    const xxe = writeTempFile("xxe.xml", `<!DOCTYPE foo [<!ENTITY x "y">]><testsuites/>`);
    const xxeRes = evaluateJunitXml(xxe, 1);
    expect(xxeRes.findings[0]?.message).toContain("DOCTYPE/ENTITY");

    const missingXml = evaluateJunitXml("/nonexistent/junit.xml", 1);
    expect(missingXml.findings[0]?.rule).toBe("junit-gate-failed");

    const failedCase = writeTempFile(
      "failed.xml",
      `<testsuites><testsuite name="u" tests="1"><testcase name="a"><failure message="boom"/></testcase></testsuite></testsuites>`,
    );
    const failedRes = evaluateJunitXml(failedCase, 2);
    expect(failedRes.summary.failedCases).toBe(1);
    expect(failedRes.findings.length).toBeGreaterThanOrEqual(2);
  });

  it("treats Stryker Timeout as detected while failing CompileError, Ignored, NoCoverage, low score, and missing domain files", () => {
    const config = parseConfigText('[ts]\ndomain_paths = ["src/domain"]\n');
    expect(evaluateStrykerReport("/nonexistent/mutation.json", 0.8, config).findings).toHaveLength(
      1,
    );
    const badJson = writeTempFile("broken.json", "{not-json");
    expect(evaluateStrykerReport(badJson, 0.8, config).findings).toHaveLength(1);
    const emptyMutants = writeTempFile("empty.json", JSON.stringify({ files: {} }));
    expect(evaluateStrykerReport(emptyMutants, 0.8, config).findings).toHaveLength(1);
    const goodPath = writeTempFile(
      "good.json",
      JSON.stringify({
        files: {
          "src/domain/pricing.ts": {
            source: "export const a=1;",
            mutants: [
              { id: "0", status: "Killed" },
              { id: "1", status: "Killed" },
              { id: "2", status: "Killed" },
              { id: "3", status: "Timeout" },
              { id: "4", status: "Survived" },
            ],
          },
        },
      }),
    );
    const goodRes = evaluateStrykerReport(goodPath, 0.8, config, ["src/domain/pricing.ts"]);
    expect(goodRes.findings).toHaveLength(0);
    expect(goodRes.summary.score).toBe(0.8);

    const typeOnlyDir = fs.mkdtempSync(path.join(os.tmpdir(), "sg-ts-types-"));
    tempDirs.push(typeOnlyDir);
    fs.mkdirSync(path.join(typeOnlyDir, "src", "domain"), { recursive: true });
    fs.writeFileSync(
      path.join(typeOnlyDir, "src", "domain", "ports.ts"),
      "export interface Port { readonly run: () => void; }\n",
      "utf8",
    );
    fs.writeFileSync(path.join(typeOnlyDir, "src/domain/pricing.ts"), "export const a=1;");
    const withTypeOnly = evaluateStrykerReport(
      goodPath,
      0.8,
      config,
      ["src/domain/pricing.ts", "src/domain/ports.ts"],
      typeOnlyDir,
    );
    expect(withTypeOnly.findings).toHaveLength(0);

    const badPath = writeTempFile(
      "bad.json",
      JSON.stringify({
        files: {
          "src/domain/pricing.ts": {
            source: "export const a=1;",
            mutants: [
              { id: "5", status: "Killed" },
              { id: "6", status: "NoCoverage" },
              { id: "7", status: "Ignored" },
              { id: "8", status: "CompileError" },
            ],
          },
        },
      }),
    );
    const badRes = evaluateStrykerReport(badPath, 0.8, config, [
      "src/domain/pricing.ts",
      "src/domain/missing.ts",
    ]);
    expect(badRes.findings.length).toBeGreaterThanOrEqual(4);
    expect(badRes.findings.some((f) => f.path === "src/domain/missing.ts")).toBe(true);
  });
});
