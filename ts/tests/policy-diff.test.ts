import fs from "node:fs";
import path from "node:path";
import { expect, it } from "vitest";
import { GENERATED_TASK_RUNNER } from "../src/config-defaults.ts";
import { evaluateCheck } from "../src/index.ts";
import { capture, commit, repo } from "./policy-repo.ts";

const BASE_POLICY = [
  "[ts]",
  'source_roots = ["src"]',
  'test_roots = ["tests"]',
  'domain_paths = ["src/domain"]',
  "react = true",
  "max_file_loc = 300",
  "max_function_loc = 50",
  "",
  "[[ts.layer_rules]]",
  'name = "no-ui-in-domain"',
  'from = ["src/domain"]',
  'forbid = ["src/ui"]',
  "",
  "[ts-verification]",
  'runner = ["vitest"]',
  "min_tests = 10",
  "mutation_score = 0.85",
  "",
  "[[ts-verification.areas]]",
  'id = "domain"',
  'paths = ["src/domain"]',
  'tests = ["order_ok"]',
  'gates = ["mutation"]',
  'regressions = { order_ok = "expected failure" }',
  'profile_checks = { ios = ["sim_check"] }',
].join("\n");

function setupRepo() {
  const root = repo(BASE_POLICY);
  fs.mkdirSync(path.join(root, "src/domain"), { recursive: true });
  fs.mkdirSync(path.join(root, "tests"), { recursive: true });
  fs.writeFileSync(path.join(root, "src/domain/order.ts"), "export const VALUE = 1;\n");
  fs.writeFileSync(path.join(root, "tests/order.test.ts"), "export const ok = true;\n");
  fs.writeFileSync(path.join(root, "package.json"), '{"name":"demo"}\n');
  fs.writeFileSync(path.join(root, "tsconfig.json"), '{"compilerOptions":{"strict":true}}\n');
  commit(root);
  return root;
}

it("reports zero weakenings on tightening, additive policy changes, and everyday dev files", () => {
  const root = setupRepo();
  const tighter =
    BASE_POLICY.replace("max_file_loc = 300", "max_file_loc = 250").replace(
      "min_tests = 10",
      "min_tests = 12",
    ) + '\n[[ts-verification.areas]]\nid = "extra"\npaths = ["src"]\n';
  fs.writeFileSync(path.join(root, "slop-guard.toml"), tighter);
  fs.writeFileSync(
    path.join(root, "package.json"),
    '{"name":"demo","dependencies":{"zod":"^3.0.0"}}\n',
  );
  fs.writeFileSync(path.join(root, "vitest.config.ts"), "export default {};\n");
  fs.writeFileSync(path.join(root, "vite.config.ts"), "export default {};\n");
  fs.writeFileSync(path.join(root, ".gitignore"), "dist/\n");

  const res = evaluateCheck(root, undefined, { baseRef: "HEAD" });
  expect(res.ok).toBe(true);
  expect(res.policyWeakenings).toEqual([]);
});

it("detects semantic policy weakenings without blocking local check", () => {
  const root = setupRepo();
  const weaker = [
    "[ts]",
    'source_roots = ["src"]',
    'test_roots = ["tests"]',
    "domain_paths = []",
    'disabled_rules = ["max-nesting-depth"]',
    'exclude_paths = ["src/legacy"]',
    "react = false",
    "max_file_loc = 500",
    "max_function_loc = 80",
    "",
    "[ts-verification]",
    'runner = ["echo", "ok"]',
    "min_tests = 5",
    "mutation_score = 0.5",
    "",
    "[[ts-verification.areas]]",
    'id = "domain"',
    'paths = ["src/domain"]',
    "tests = []",
    "gates = []",
  ].join("\n");
  fs.writeFileSync(path.join(root, "slop-guard.toml"), weaker);
  fs.writeFileSync(
    path.join(root, "waivers.toml"),
    [
      "[[waiver]]",
      'rule = "no-comments"',
      'path = "src/domain/order.ts"',
      'reason = "temporary"',
      'expires = "2099-01-01"',
    ].join("\n"),
  );

  const out = capture()(["check", root, "--base", "HEAD"]);
  expect(out.code).toBe(0);
  expect(out.stdout).toContain("Notice  Policy weakened");
  for (const snippet of [
    "max_file_loc raised 300 -> 500",
    "max_function_loc raised 50 -> 80",
    "disabled_rules expanded: max-nesting-depth",
    "domain_paths removed: src/domain",
    "react disabled",
    "layer_rules removed: no-ui-in-domain",
    "verification.min_tests lowered 10 -> 5",
    "verification.mutation_score lowered 0.85 -> 0.5",
    "verification.runner changed",
    "verification area 'domain' removed tests: order_ok",
    "verification area 'domain' removed gates: mutation",
    "verification area 'domain' changed regression 'order_ok'",
    "verification area 'domain' removed 'ios' checks: sim_check",
    "waiver added: no-comments on src/domain/order.ts",
  ]) {
    expect(out.stdout).toContain(snippet);
  }
});

it("reports waiver extensions, conformance manifest weakenings, and policy removal", () => {
  const root = setupRepo();
  fs.writeFileSync(
    path.join(root, "waivers.toml"),
    [
      "[[waiver]]",
      'rule = "no-comments"',
      'path = "src/domain/order.ts"',
      'reason = "short"',
      'expires = "2028-01-01"',
    ].join("\n"),
  );
  fs.mkdirSync(path.join(root, "verification"), { recursive: true });
  const manifest = {
    version: 1,
    areas: [
      {
        name: "order",
        covered_sha256: {},
        conformance: {
          transitions_sha256: "abc",
          min_sequences: 4,
          negative_fixtures: ["neg-a", "neg-b"],
        },
      },
    ],
  };
  fs.writeFileSync(path.join(root, "verification/manifest.json"), JSON.stringify(manifest));
  commit(root);

  fs.writeFileSync(
    path.join(root, "waivers.toml"),
    [
      "[[waiver]]",
      'rule = "no-comments"',
      'path = "src/domain/order.ts"',
      'reason = "longer"',
      'expires = "2029-06-01"',
    ].join("\n"),
  );
  const [firstArea] = manifest.areas;
  expect(firstArea).toBeDefined();
  if (firstArea) {
    firstArea.conformance.min_sequences = 2;
    firstArea.conformance.negative_fixtures = ["neg-a"];
  }
  fs.writeFileSync(path.join(root, "verification/manifest.json"), JSON.stringify(manifest));

  const res = evaluateCheck(root, undefined, { baseRef: "HEAD" });
  expect(res.ok).toBe(true);
  const joined = res.policyWeakenings.join("\n");
  expect(joined).toContain("waiver extended: no-comments");
  expect(joined).toContain("conformance area 'order' lowered min_sequences 4 -> 2");
  expect(joined).toContain("conformance area 'order' removed negative_fixtures: neg-b");

  fs.unlinkSync(path.join(root, "verification/manifest.json"));
  fs.unlinkSync(path.join(root, "slop-guard.toml"));
  const removed = evaluateCheck(root, undefined, { baseRef: "HEAD" });
  expect(removed.ok).toBe(true);
  expect(removed.policyWeakenings).toContain("verification/manifest.json removed");
  expect(removed.policyWeakenings).toContain("policy removed (slop-guard.toml)");
});

it("reports narrowed layer rules, manifest area removals or parse errors, and unparseable base policy", () => {
  const root = setupRepo();
  fs.mkdirSync(path.join(root, "verification"), { recursive: true });
  fs.writeFileSync(
    path.join(root, "verification/manifest.json"),
    JSON.stringify({
      version: 1,
      areas: [
        { name: "zeta", covered_sha256: {} },
        {
          name: "alpha",
          covered_sha256: {},
          conformance: { min_sequences: 4, negative_fixtures: ["neg-a"] },
        },
      ],
    }),
  );
  const expandedBase = BASE_POLICY.replace(
    'from = ["src/domain"]',
    'from = ["src/domain", "src/shared"]',
  ).replace('forbid = ["src/ui"]', 'forbid = ["src/ui", "src/db"]');
  fs.writeFileSync(path.join(root, "slop-guard.toml"), expandedBase);
  commit(root);

  fs.writeFileSync(path.join(root, "slop-guard.toml"), BASE_POLICY);
  fs.writeFileSync(
    path.join(root, "verification/manifest.json"),
    JSON.stringify({ version: 1, areas: [{ name: "zeta", covered_sha256: {} }] }),
  );
  const res = evaluateCheck(root, undefined, { baseRef: "HEAD" });
  expect(res.policyWeakenings).toEqual(
    expect.arrayContaining([
      "layer rule 'no-ui-in-domain' removed from: src/shared",
      "layer rule 'no-ui-in-domain' removed forbid: src/db",
      "conformance manifest removed area 'alpha'",
    ]),
  );

  fs.writeFileSync(path.join(root, "verification/manifest.json"), "{");
  expect(evaluateCheck(root, undefined, { baseRef: "HEAD" }).policyWeakenings).toContain(
    "verification/manifest.json could not be compared",
  );

  fs.writeFileSync(path.join(root, "slop-guard.toml"), "[ts]\nunknown_bad_key = true\n");
  commit(root);
  fs.writeFileSync(path.join(root, "slop-guard.toml"), BASE_POLICY);
  expect(evaluateCheck(root, undefined, { baseRef: "HEAD" }).policyWeakenings).toEqual([
    "Could not parse base policy for weakening comparison.",
  ]);
});

it("annotates verification.runner changes targeting generated verification/run-guard only on exact match", () => {
  const root = setupRepo();
  const toTaskRunner = BASE_POLICY.replace(
    'runner = ["vitest"]',
    `runner = ${JSON.stringify(GENERATED_TASK_RUNNER)}`,
  );
  fs.writeFileSync(path.join(root, "slop-guard.toml"), toTaskRunner);
  expect(evaluateCheck(root, undefined, { baseRef: "HEAD" }).policyWeakenings).toContain(
    "verification.runner changed (target: verification/run-guard; review launcher and tasks)",
  );

  const nearMatch = BASE_POLICY.replace(
    'runner = ["vitest"]',
    'runner = ["uv", "run", "python", "verification/run-guard"]',
  );
  fs.writeFileSync(path.join(root, "slop-guard.toml"), nearMatch);
  expect(evaluateCheck(root, undefined, { baseRef: "HEAD" }).policyWeakenings).toContain(
    "verification.runner changed",
  );

  const removed = BASE_POLICY.replace('runner = ["vitest"]', "runner = []");
  fs.writeFileSync(path.join(root, "slop-guard.toml"), removed);
  expect(evaluateCheck(root, undefined, { baseRef: "HEAD" }).policyWeakenings).toContain(
    "verification.runner removed",
  );
});
