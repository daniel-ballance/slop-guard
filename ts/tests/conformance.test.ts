import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { expect, it } from "vitest";
import { evaluateConformance } from "../src/index.ts";
import { capture, commit, repo } from "./policy-repo.ts";

function digest(text: string) {
  return createHash("sha256").update(text).digest("hex");
}

function fixture(root: string, floor: unknown = 2, name = "src/a.ts") {
  const files = { [name]: digest("export const a = 1;") };
  const area = { name: "order", covered_sha256: files };
  const policy = {
    transitions_sha256: digest("commit\nreserve\n"),
    min_sequences: floor,
    negative_fixtures: ["stale-version"],
  };
  const raw = JSON.stringify({ version: 1, areas: [{ ...area, conformance: policy }] });
  fs.mkdirSync(path.join(root, "verification"), { recursive: true });
  fs.writeFileSync(path.join(root, "verification/manifest.json"), raw);
  const report = {
    version: 1,
    manifest_sha256: digest(raw),
    areas: [
      {
        ...area,
        expected: ["reserve", "commit"],
        exercised: ["commit", "reserve"],
        sequences: ["reserve,cancel", "reserve,commit"],
        detected: ["stale-version"],
        counterexamples: [],
      },
    ],
  };
  const file = path.join(root, "evidence.json");
  fs.writeFileSync(file, JSON.stringify(report));
  return { file, report };
}

it("pins conformance to the base manifest and reports distinct coverage", () => {
  const root = repo();
  const { file } = fixture(root);
  commit(root);
  const args = [
    "check",
    root,
    "--json",
    "--base",
    "HEAD",
    "--conformance-report",
    path.basename(file),
  ];
  const call = capture();
  expect(call(args)).toMatchObject({
    code: 0,
    json: { gates: { conformance: { order: { transitions: 2, sequences: 2, detected: 1 } } } },
  });
  fixture(root, 1);
  expect(call(args)).toMatchObject({
    code: 1,
    json: { violations: [{ rule: "conformance-gate-failed", blocking: true }] },
  });
  expect(call([...args, "--conformance-report", file]).code).toBe(2);
});

it("fails closed on conflicting inventories, exceptions, missing controls or inflated exploration", () => {
  const root = repo();
  const { file, report } = fixture(root);
  for (const change of [
    { expected: [] },
    { expected: ["commit"], exercised: ["commit"] },
    { exercised: ["reserve", "reserve"] },
    { exercised: ["commit", "other"] },
    { sequences: ["only"] },
    { sequences: ["a", "a"] },
    { sequences: [1, 2] },
    { counterexamples: ["retry"] },
    { detected: [] },
    { detected: ["other"] },
    { covered_sha256: {} },
    { skipped: true },
    { name: "other" },
  ]) {
    fs.writeFileSync(
      file,
      JSON.stringify({ ...report, areas: [{ ...report.areas[0], ...change }] }),
    );
    expect(evaluateConformance(root, file).findings[0]?.rule).toBe("conformance-gate-failed");
  }
  for (const floor of [0, -1, true, "1", null]) {
    fixture(root, floor);
    expect(evaluateConformance(root, file).findings).toHaveLength(1);
  }
});

it("rejects malformed and stale evidence, duplicate keys, aliases and symlinked inputs", () => {
  const root = repo();
  const { file, report } = fixture(root);
  const raw = JSON.stringify(report);
  for (const invalid of [
    "{",
    raw.replace('"version":1', '"version":1.0'),
    raw.replace('"version":1', '"version":NaN'),
    raw.replace('"version":1', '"version":0,"version":1'),
    JSON.stringify({ ...report, areas: report.areas.concat(report.areas) }),
    JSON.stringify({ ...report, manifest_sha256: "a".repeat(64) }),
  ]) {
    fs.writeFileSync(file, invalid);
    expect(evaluateConformance(root, file).findings).toHaveLength(1);
  }
  fs.symlinkSync("src", path.join(root, "alias"), "dir");
  for (const name of ["alias/a.ts", "src/../src/a.ts", "/src/a.ts"]) {
    fixture(root, 2, name);
    expect(evaluateConformance(root, file).findings).toHaveLength(1);
  }
  fixture(root);
  fs.writeFileSync(path.join(root, "src/a.ts"), "export const a = 2;");
  expect(evaluateConformance(root, file).findings).toHaveLength(1);
});

it("keeps the reviewed sequence floor and negative fixtures under an approved manifest", () => {
  const root = repo();
  const { file, report } = fixture(root);
  commit(root);
  const message = (raw: unknown, approved = true) => {
    fs.writeFileSync(file, JSON.stringify(raw));
    return evaluateConformance(root, file, "HEAD", approved).findings[0]?.message ?? "";
  };
  const lowered = fixture(root, 1).report;
  expect(message(lowered, false)).toBe("Unapproved conformance manifest change vs --base");
  expect(message(lowered)).toBe("");
  const area = lowered.areas[0];
  if (!area) throw new Error("fixture area");
  expect(message({ ...lowered, areas: [{ ...area, sequences: ["reserve,commit"] }] })).toBe(
    "Sequence floor of the reviewed base (2) still applies to this change",
  );

  const manifest = path.join(root, "verification/manifest.json");
  const raw = fs.readFileSync(manifest, "utf8").replace("stale-version", "fresh");
  fs.writeFileSync(manifest, raw);
  const first = report.areas[0];
  if (!first) throw new Error("fixture area");
  const swapped = (detected: string[]) => ({
    ...report,
    manifest_sha256: digest(raw),
    areas: [{ ...first, detected }],
  });
  expect(message(swapped(["fresh"]))).toContain(
    "Negative fixtures of the reviewed base still apply",
  );
  expect(message(swapped(["fresh", "stale-version"]))).toBe("");
  expect(message(swapped(["fresh", "stale-version", "invented"]))).toBe(
    "Negative fixture mismatch",
  );
});
