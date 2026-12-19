/**
 * Unified verification orchestrator for refsvc-ts (static, independent tsc coverage, depcruise canaries, tests+JUnit, --live, --mutate, --formal).
 */

import { execFileSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { z } from "zod";

const DepCruiseSchema = z.object({
  summary: z.object({
    totalCruised: z.number().int(),
    error: z.number().int(),
    violations: z.array(
      z.object({
        from: z.string(),
        to: z.string(),
        rule: z.object({ name: z.string() }),
      }),
    ),
  }),
});

const ROOT = path.resolve(import.meta.dirname, "..");
const TS_PKG_DIR = path.resolve(ROOT, "..", "ts");
const DEFAULT_SLOP_GUARD_CLI = path.resolve(TS_PKG_DIR, "dist", "cli.js");
function resolveSlopGuardCli(): string {
  const override = process.env["SLOP_GUARD_TS_BIN"]?.trim();
  if (override !== undefined && override.length > 0) {
    if (!fs.existsSync(override)) {
      throw new Error(`SLOP_GUARD_TS_BIN does not exist: ${override}`);
    }
    return override;
  }
  if (!fs.existsSync(DEFAULT_SLOP_GUARD_CLI)) {
    console.log("\n=== Building sibling slop-guard-ts CLI (dist/cli.js missing) ===");
    execFileSync("pnpm", ["install", "--frozen-lockfile", "--ignore-scripts"], {
      cwd: TS_PKG_DIR,
      stdio: "inherit",
    });
    execFileSync("pnpm", ["run", "build"], { cwd: TS_PKG_DIR, stdio: "inherit" });
  }
  return DEFAULT_SLOP_GUARD_CLI;
}

function runStep(label: string, cmd: string, args: readonly string[], cwd: string = ROOT): void {
  console.log(`\n=== ${label} ===`);
  execFileSync(cmd, args, { cwd, stdio: "inherit" });
}

function listFilesRecursive(dir: string): string[] {
  const results: string[] = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      results.push(...listFilesRecursive(full));
    } else if (entry.isFile() && /\.(?:ts|tsx)$/.test(entry.name)) {
      results.push(path.resolve(full));
    }
  }
  return results;
}

function listTscCoveredFiles(tsconfigName: string): ReadonlySet<string> {
  const out = execFileSync(
    "pnpm",
    ["exec", "tsc", "-p", tsconfigName, "--noEmit", "--listFilesOnly"],
    { cwd: ROOT, encoding: "utf8" },
  );
  const covered = new Set<string>();
  for (const line of out.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (trimmed.length > 0) {
      covered.add(path.resolve(trimmed));
    }
  }
  return covered;
}

function assertAllCovered(
  label: string,
  expected: readonly string[],
  covered: ReadonlySet<string>,
): void {
  if (expected.length === 0) {
    throw new Error(`${label} expected non-empty source set.`);
  }
  const missing = expected.filter((file) => !covered.has(file));
  if (missing.length > 0) {
    throw new Error(`${label} missed files: ${missing.join(", ")}`);
  }
}

function verifyTscFullCoverage(): void {
  console.log("\n=== tsc --listFilesOnly independent environment coverage ===");
  const serverCovered = listTscCoveredFiles("tsconfig.server.json");
  const uiCovered = listTscCoveredFiles("tsconfig.ui.json");
  const testsCovered = listTscCoveredFiles("tsconfig.tests.json");

  const uiPrefix = `${path.resolve(ROOT, "src", "interfaces", "ui")}${path.sep}`;
  const allSrc = listFilesRecursive(path.join(ROOT, "src"));
  const uiSrc = allSrc.filter((f) => f.startsWith(uiPrefix));
  const serverSrc = allSrc.filter((f) => !f.startsWith(uiPrefix) && !f.endsWith("vite-env.d.ts"));
  const allTests = listFilesRecursive(path.join(ROOT, "tests"));

  assertAllCovered("tsconfig.server.json", serverSrc, serverCovered);
  assertAllCovered("tsconfig.ui.json", uiSrc, uiCovered);
  assertAllCovered("tsconfig.tests.json", allTests, testsCovered);
  console.log(
    `Independent tsc coverage verified: server=${String(serverSrc.length)}, ui=${String(uiSrc.length)}, tests=${String(allTests.length)}.`,
  );
}

function runDepCruiseNegativeCanary(
  relDir: string,
  code: string,
  expectedRule: string,
  expectedTo: string,
): void {
  const token = crypto.randomBytes(6).toString("hex");
  const relCanary = path.posix.join(relDir, `_canary_${token}.ts`);
  const absCanary = path.join(ROOT, relCanary);
  const fd = fs.openSync(absCanary, "wx");
  fs.writeFileSync(fd, code, "utf8");
  fs.closeSync(fd);

  const cleanup = (): void => {
    fs.rmSync(absCanary, { force: true });
  };
  const onSignal = (): void => {
    cleanup();
    process.exit(130);
  };
  process.once("SIGINT", onSignal);
  process.once("SIGTERM", onSignal);

  let rawJson = "";
  try {
    rawJson = execFileSync(
      "pnpm",
      ["exec", "depcruise", "src", "--config", ".dependency-cruiser.cjs", "--output-type", "json"],
      { cwd: ROOT, encoding: "utf8", stdio: "pipe" },
    );
  } catch (error: unknown) {
    const out =
      typeof error === "object" && error !== null && "stdout" in error
        ? (error as { stdout?: unknown }).stdout
        : "";
    rawJson = typeof out === "string" ? out : Buffer.isBuffer(out) ? out.toString("utf8") : "";
  } finally {
    process.off("SIGINT", onSignal);
    process.off("SIGTERM", onSignal);
    cleanup();
  }

  const parsed = DepCruiseSchema.parse(JSON.parse(rawJson));
  const matched = parsed.summary.violations.some(
    (v) => v.rule.name === expectedRule && v.from === relCanary && v.to === expectedTo,
  );
  if (!matched) {
    throw new Error(
      `dependency-cruiser canary did not report exact violation (${expectedRule}: ${relCanary} -> ${expectedTo}).`,
    );
  }
}

function verifyDependencyCruiserWithCanary(): void {
  console.log("\n=== dependency-cruiser + structured negative canaries ===");
  const jsonOut = execFileSync(
    "pnpm",
    ["exec", "depcruise", "src", "--config", ".dependency-cruiser.cjs", "--output-type", "json"],
    { cwd: ROOT, encoding: "utf8" },
  );
  const parsed = DepCruiseSchema.parse(JSON.parse(jsonOut));
  if (parsed.summary.totalCruised < 10) {
    throw new Error(
      `dependency-cruiser false-green guard triggered: only ${String(parsed.summary.totalCruised)} modules cruised!`,
    );
  }
  if (parsed.summary.error > 0) {
    throw new Error(
      `dependency-cruiser reported ${String(parsed.summary.error)} boundary error(s).`,
    );
  }

  runDepCruiseNegativeCanary(
    "src/domain",
    'import { SqliteOrderRepository } from "../db/sqlite-order-repo.ts";\nexport const canary = SqliteOrderRepository;\n',
    "domain-is-pure",
    "src/db/sqlite-order-repo.ts",
  );
  runDepCruiseNegativeCanary(
    "src/interfaces/ui",
    'import fs from "node:fs";\nexport const canary = fs;\n',
    "ui-no-node-core",
    "fs",
  );
  console.log(
    `dependency-cruiser passed (${String(parsed.summary.totalCruised)} modules cruised, domain-is-pure + ui-no-node-core canaries verified).`,
  );
}

function checkConformance(cli: string, formal: boolean, gates: string[]) {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "refsvc-conformance-"));
  try {
    const file = path.join(tmp, "orders.json");
    const output = execFileSync(
      process.execPath,
      ["scripts/conformance/main.ts", "--report", file, ...(formal ? ["--formal"] : [])],
      { cwd: ROOT, encoding: "utf8", stdio: ["ignore", "pipe", "inherit"] },
    );
    console.log(output.trim().split("\n").at(-1));
    publish(file, "conformance.json");
    runStep("Isolated JUnit, mutation and model evidence gates", process.execPath, [
      cli,
      "check",
      ".",
      ...gates,
      "--conformance-report",
      file,
    ]);
  } finally {
    fs.rmSync(tmp, { force: true, recursive: true });
  }
}

const args = new Set(process.argv.slice(2));
const folder = process.env["SLOP_GUARD_EVIDENCE"];
function publish(source: string, name: string) {
  if (folder) fs.copyFileSync(source, path.join(folder, name));
}

if (args.has("--planned")) {
  const plan = z
    .object({
      gates: z.array(z.string()),
      checks: z.array(z.string()),
      areas: z.record(z.string(), z.unknown()),
    })
    .parse(JSON.parse(process.env["SLOP_GUARD_PLAN"] ?? ""));
  if (plan.checks.length) args.add("--live");
  if (plan.gates.includes("mutation")) args.add("--mutate");
  if (Object.hasOwn(plan.areas, "formal")) args.add("--formal");
}
const slopGuardCli = resolveSlopGuardCli();
const junitPath = path.join(ROOT, "reports", "junit.xml");
fs.mkdirSync(path.dirname(junitPath), { recursive: true });

runStep("Isolated slop-guard-ts static check", process.execPath, [slopGuardCli, "check", "."]);
runStep("Check model inputs", process.execPath, ["scripts/conformance/main.ts", "--check-inputs"]);
runStep("Build server + strict React Compiler UI", "pnpm", ["run", "build"]);
runStep("TypeScript 7 strict typecheck", "pnpm", ["run", "typecheck"]);
verifyTscFullCoverage();
runStep("Oxlint type-aware check", "pnpm", ["run", "lint"]);
runStep("Oxfmt check", "pnpm", ["run", "format:check"]);
runStep("Knip dead-code check", "pnpm", ["run", "knip"]);
verifyDependencyCruiserWithCanary();
runStep("Vitest unit/property/integration/UI + coverage + JUnit", "pnpm", [
  "exec",
  "vitest",
  "run",
  "--coverage.enabled",
  "--coverage.reporter=text",
  "--coverage.reporter=lcov",
  "--reporter=default",
  "--reporter=junit",
  `--outputFile.junit=${junitPath}`,
]);
publish(junitPath, "junit.xml");
publish(path.join(ROOT, "coverage/lcov.info"), "coverage.info");
const gates = ["--junit", junitPath, "--min-tests", "10"];

function verifyLive() {
  const dir = path.join(ROOT, "artifacts", "live");
  const previous = new Set(fs.existsSync(dir) ? fs.readdirSync(dir) : []);
  runStep("Live verification harness", process.execPath, [
    path.join(ROOT, "scripts", "verify-live.ts"),
  ]);
  if (!folder) return;
  const [id] = z
    .tuple([z.string()])
    .parse(fs.readdirSync(dir).filter((name) => !previous.has(name)));
  const flow = z.object({ id: z.string().regex(/^[a-z0-9-]+$/), ok: z.literal(true) });
  const report = z
    .object({ runId: z.literal(id), ok: z.literal(true), flows: z.array(flow) })
    .parse(JSON.parse(fs.readFileSync(path.join(dir, id, "report.json"), "utf8")));
  const cases = report.flows.map((f) => '<testcase name="' + f.id + '"/>');
  fs.writeFileSync(
    path.join(folder, "checks.xml"),
    '<testsuite name="live">' + cases.join("") + "</testsuite>",
  );
}

if (args.has("--live")) verifyLive();

if (args.has("--mutate")) {
  runStep("Stryker 10 domain mutation testing", "pnpm", ["run", "mutate"]);
  const report = path.join(ROOT, "reports", "mutation", "mutation.json");
  publish(report, "stryker.json");
  gates.push("--stryker-report", report, "--stryker-min-score", "0.85");
}

checkConformance(slopGuardCli, args.has("--formal"), gates);

console.log("\nALL CHECKS PASSED.");
