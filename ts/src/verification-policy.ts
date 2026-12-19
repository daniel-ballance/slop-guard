import { isRecord } from "./syntax.ts";

function table(value: unknown, keys?: string[]) {
  if (!isRecord(value) || (keys && Object.keys(value).some((k) => !keys.includes(k))))
    throw new Error("Invalid verification table or unknown verification key.");
  return value;
}

function text(value: unknown) {
  if (typeof value !== "string" || !value.trim() || value.trim() !== value)
    throw new Error("Expected a nonempty verification string without surrounding whitespace.");
  return value;
}

function strings(value: unknown = []): string[] {
  if (!Array.isArray(value)) throw new Error("Expected verification array of strings.");
  return value.map(text);
}

function prefix(value: string) {
  if (
    value !== "." &&
    (value.includes("\\") || value.split("/").some((p) => ["", ".", "..", "*"].includes(p)))
  )
    throw new Error("Expected project-relative verification prefix: " + value);
  return value;
}

function area(raw: unknown) {
  const data = table(raw, ["id", "paths", "needs", "tests", "checks", "gates", "regressions"]);
  const gates = strings(data["gates"]);
  if (gates.some((gate) => !["mutation", "branches", "conformance"].includes(gate)))
    throw new Error("Unknown verification gate.");
  const regressions = Object.entries(table(data["regressions"] ?? {})).map(
    ([name, expected]): [string, string] => [text(name), text(expected)],
  );
  return {
    id: text(data["id"]),
    paths: strings(data["paths"]).map(prefix),
    needs: strings(data["needs"]),
    tests: strings(data["tests"]),
    checks: strings(data["checks"]),
    gates,
    regressions,
  };
}

function thresholds(data: Record<string, unknown>) {
  const minTests = data["min_tests"] ?? 1;
  const score = data["mutation_score"] ?? 0.8;
  if (typeof minTests !== "number" || !Number.isSafeInteger(minTests) || minTests < 1)
    throw new Error("verification.min_tests must be a positive integer.");
  if (typeof score !== "number" || !(score > 0 && score <= 1))
    throw new Error("verification.mutation_score must be in (0, 1].");
  return { minTests, score };
}

export function parseVerification(raw: unknown = {}) {
  const data = table(raw, ["runner", "areas", "min_tests", "mutation_score"]);
  const { minTests, score } = thresholds(data);
  const rules = data["areas"] ?? [];
  if (!Array.isArray(rules)) throw new Error("verification.areas must be an array.");
  const areas = rules.map(area);
  const names = new Set(areas.map((a) => a.id));
  if (names.size !== areas.length || areas.some((a) => a.needs.some((n) => !names.has(n))))
    throw new Error("Duplicate verification area or unknown dependency.");
  return { runner: strings(data["runner"]), areas, minTests, score };
}

export type Verification = ReturnType<typeof parseVerification>;
