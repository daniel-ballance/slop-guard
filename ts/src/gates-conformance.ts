import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { createFinding } from "./findings.ts";
import { gitShowOptionalAtCommit, revParseCommit } from "./git.ts";
import { isRecord } from "./syntax.ts";

export const CONFORMANCE_MANIFEST = "verification/manifest.json";
const id = /^[a-zA-Z0-9_.:,-]+$/;
type Fields = Record<string, unknown>;

function ensure(condition: boolean, message: string): asserts condition {
  if (!condition) throw new Error(message);
}

function digest(value: string | Buffer): string {
  return createHash("sha256").update(value).digest("hex");
}

function regular(file: string): Buffer {
  ensure(fs.lstatSync(file).isFile(), "Expected a regular file: " + file);
  return fs.readFileSync(file);
}

function input(root: string, name: string): Buffer {
  let file = root;
  for (const part of name.split("/")) {
    ensure(
      part !== "." && part !== ".." && /^[a-zA-Z0-9._-]+$/.test(part),
      "Invalid covered path: " + name,
    );
    file = path.join(file, part);
    ensure(!fs.lstatSync(file).isSymbolicLink(), "Symlink in covered path: " + name);
  }
  return regular(file);
}

function fields(value: unknown, label: string): Fields {
  ensure(isRecord(value) && Object.keys(value).length > 0, "Missing or empty " + label);
  return value;
}

function keys(obj: Fields, required: string[]) {
  ensure(
    Object.keys(obj).length === required.length && required.every((key) => Object.hasOwn(obj, key)),
    "Unexpected or missing fields",
  );
}

function ids(value: unknown, label: string): string[] {
  ensure(Array.isArray(value) && value.length > 0, "Missing or empty " + label);
  const result = new Set<string>();
  for (const item of value) {
    ensure(typeof item === "string" && id.test(item), "Invalid " + label + " ID");
    ensure(!result.has(item), "Repeated " + label + " ID");
    result.add(item);
  }
  return [...result].toSorted();
}

/** Check key tokens in syntactically valid JSON before trusting the last value returned by JSON.parse. */
function uniqueKeys(text: string) {
  const objects: Set<string>[] = [];
  for (const match of text.matchAll(
    /"(?:[^"\\]|\\.)*"\s*:?|[{}]|-?\d+(?:\.\d+)?(?:[Ee][+-]?\d+)?/g,
  )) {
    const token = match[0];
    if (token === "{") objects.push(new Set());
    else if (token === "}") objects.pop();
    else if (token.endsWith(":")) {
      const key: unknown = JSON.parse(token.slice(0, -1));
      const current = objects.at(-1);
      ensure(
        typeof key === "string" && current !== undefined && !current.has(key),
        "Duplicate JSON key",
      );
      current.add(key);
    } else if (!token.startsWith('"')) ensure(/^-?\d+$/.test(token), "Expected an integer");
  }
}

function areas(text: string, manifestHash?: string) {
  const doc = fields(JSON.parse(text), "document");
  uniqueKeys(text);
  const required = ["version", "areas"];
  if (manifestHash !== undefined) {
    required.push("manifest_sha256");
    ensure(doc["manifest_sha256"] === manifestHash, "Report manifest hash mismatch");
  }
  keys(doc, required);
  ensure(doc["version"] === 1, "Expected version 1");
  const list = doc["areas"];
  ensure(Array.isArray(list) && list.length > 0, "Missing or empty areas");
  const result = new Map<string, Fields>();
  for (const entry of list) {
    const area = fields(entry, "area");
    const name = area["name"];
    ensure(
      typeof name === "string" && id.test(name) && !result.has(name),
      "Invalid or duplicate area name",
    );
    result.set(name, area);
  }
  return result;
}

function baseFloor(pinned: Fields | undefined) {
  const policy = pinned?.["conformance"];
  if (!isRecord(policy)) return { floor: 0, fixtures: [] as string[] };
  const floor = policy["min_sequences"];
  const fixtures = policy["negative_fixtures"];
  return {
    floor: typeof floor === "number" && Number.isSafeInteger(floor) ? floor : 0,
    fixtures: Array.isArray(fixtures)
      ? fixtures.filter((item): item is string => typeof item === "string")
      : [],
  };
}

function baseRequirements(
  reviewed: ReturnType<typeof baseFloor>,
  sequences: readonly string[],
  fixtures: readonly string[],
  detected: readonly string[],
) {
  ensure(
    reviewed.floor <= sequences.length,
    "Sequence floor of the reviewed base (" +
      String(reviewed.floor) +
      ") still applies to this change",
  );
  const missing = reviewed.fixtures.filter((item) => !detected.includes(item));
  ensure(
    missing.length === 0,
    "Negative fixtures of the reviewed base still apply to this change: " + missing.join(", "),
  );
  ensure(
    fixtures.every((item) => detected.includes(item)) &&
      detected.every((item) => fixtures.includes(item) || reviewed.fixtures.includes(item)),
    "Negative fixture mismatch",
  );
}

function validateArea(root: string, area: Fields, evidence: Fields, pinned?: Fields) {
  keys(evidence, [
    "name",
    "covered_sha256",
    "counterexamples",
    "expected",
    "exercised",
    "sequences",
    "detected",
  ]);
  const errors = evidence["counterexamples"];
  ensure(Array.isArray(errors) && errors.length === 0, "Conformance counterexamples reported");
  const files = fields(area["covered_sha256"], "covered_sha256");
  const reported = fields(evidence["covered_sha256"], "covered_sha256");
  keys(reported, Object.keys(files));
  for (const [name, hash] of Object.entries(files)) {
    ensure(
      reported[name] === hash && digest(input(root, name)) === hash,
      "Stale conformance input: " + name,
    );
  }
  const policy = fields(area["conformance"], "conformance");
  keys(policy, ["transitions_sha256", "min_sequences", "negative_fixtures"]);
  const expected = ids(evidence["expected"], "expected");
  ensure(
    digest(expected.join("\n") + "\n") === policy["transitions_sha256"],
    "Transition inventory drifted",
  );
  ensure(
    expected.join("\n") === ids(evidence["exercised"], "exercised").join("\n"),
    "Transition coverage mismatch",
  );
  const sequences = ids(evidence["sequences"], "sequences");
  const floor = policy["min_sequences"];
  ensure(
    typeof floor === "number" &&
      Number.isSafeInteger(floor) &&
      floor > 0 &&
      floor <= sequences.length,
    "Invalid or unmet sequence floor",
  );
  const fixtures = ids(policy["negative_fixtures"], "negative_fixtures");
  const detected = ids(evidence["detected"], "detected");
  baseRequirements(baseFloor(pinned), sequences, fixtures, detected);
  return { transitions: expected.length, sequences: sequences.length, detected: fixtures.length };
}

function verify(root: string, file: string, base: string | null, approved: boolean) {
  const raw = input(root, CONFORMANCE_MANIFEST);
  const decoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });
  const text = decoder.decode(raw);
  let reviewed = new Map<string, Fields>();
  if (base !== null) {
    const pinned = gitShowOptionalAtCommit(root, revParseCommit(root, base), CONFORMANCE_MANIFEST);
    ensure(approved || text === pinned, "Unapproved conformance manifest change vs --base");
    if (pinned !== null && text !== pinned) reviewed = areas(pinned);
  }
  const manifest = areas(text);
  const report = areas(decoder.decode(regular(file)), digest(raw));
  ensure(manifest.size === report.size, "Report areas disagree with manifest");
  return Object.fromEntries(
    [...manifest].map(([name, area]) => {
      const evidence = report.get(name);
      ensure(evidence !== undefined, "Missing report area: " + name);
      return [name, validateArea(root, area, evidence, reviewed.get(name))];
    }),
  );
}

/**
 * Validate conformance evidence. An approved manifest edit may add requirements; for areas it
 * keeps, the reviewed base's sequence floor and negative fixtures apply until it is the base.
 */
export function evaluateConformance(
  root: string,
  file: string,
  base: string | null = null,
  approved = false,
) {
  try {
    return { summary: verify(root, file, base, approved), findings: [] };
  } catch (err: unknown) {
    return {
      summary: {},
      findings: [
        createFinding({
          rule: "conformance-gate-failed",
          path: file,
          line: 1,
          blocking: true,
          message: err instanceof Error ? err.message : String(err),
        }),
      ],
    };
  }
}
