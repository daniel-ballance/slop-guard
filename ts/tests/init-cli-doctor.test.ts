import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import { REMOVED_RULES } from "../src/config-defaults.ts";
import {
  applyInit,
  loadConfig,
  main,
  RULE_CATALOG,
  runDoctor,
  scanWorkingTree,
} from "../src/index.ts";

const tempDirs: string[] = [];

function makeTempRepo(files: Readonly<Record<string, string>>): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "sg-ts-cli-"));
  tempDirs.push(dir);
  for (const [rel, content] of Object.entries(files)) {
    const abs = path.join(dir, rel);
    fs.mkdirSync(path.dirname(abs), { recursive: true });
    fs.writeFileSync(abs, content, "utf8");
  }
  return dir;
}

afterEach(() => {
  while (tempDirs.length > 0) {
    const dir = tempDirs.pop();
    if (dir !== undefined) {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  }
});

describe("CLI parity, workspaces, init idempotency, explain, and doctor uncovered reporting", () => {
  it("reports uncovered .svelte files in doctor and auto-detects workspaces and React in init", () => {
    const repo = makeTempRepo({
      "package.json": JSON.stringify({ dependencies: { react: "^19.0.0" } }),
      "src/renderer/App.tsx": "export function App() { return <div />; }\n",
      "src/renderer/Legacy.svelte": "<script>export let x = 1;</script>\n",
      "src/domain/order.ts": "export const ok = 1;\n",
      "src/_shims/index.ts": "export {};\n",
      "src/bootstrap/app.ts": "export const boot = 1;\n",
      "src/renderer/hooks/useFocus.ts": "export const hook = 1;\n",
    });

    const doctor = runDoctor(repo);
    expect(doctor.discoveredCounts.tsFiles).toBe(5);
    expect(doctor.discoveredCounts.unsupportedFiles).toBe(1);
    expect(doctor.unsupportedFiles).toContain("src/renderer/Legacy.svelte");

    const dryActions = applyInit(repo, { dryRun: true, includeGithub: true });
    expect(dryActions.map((a) => a.relPath)).toEqual([
      "slop-guard.toml",
      ".github/workflows/slop-guard-ts.yml",
    ]);
    expect(fs.existsSync(path.join(repo, "slop-guard.toml"))).toBe(false);

    const realActions = applyInit(repo, { includeGithub: true });
    expect(realActions).toHaveLength(2);
    const workflow = fs.readFileSync(
      path.join(repo, ".github/workflows/slop-guard-ts.yml"),
      "utf8",
    );
    expect(workflow).toMatch(/slop-guard\/ts@[0-9a-f]{40}\s/);
    expect(workflow).toContain("base-ref:");
    expect(workflow).not.toContain("policy-ref:");
    const toml = fs.readFileSync(path.join(repo, "slop-guard.toml"), "utf8");
    expect(toml).toContain("react = true");
    expect(toml).toContain("src/renderer");
    expect(toml).toContain("src/domain");

    expect(applyInit(repo, { includeGithub: true })).toHaveLength(0);
  });

  it("auto-detects pnpm-workspace.yaml and package.json workspaces and allows member manifests", () => {
    const pnpmMono = makeTempRepo({
      "pnpm-workspace.yaml": 'packages:\n  - "packages/*"\n  - "apps/web"\n',
      "packages/core/package.json": '{"name":"@mono/core"}\n',
      "packages/core/src/math.ts": "export const add = (a: number, b: number): number => a + b;\n",
      "apps/web/package.json": '{"name":"@mono/web"}\n',
      "apps/web/src/page.ts": "export const title = 'hello';\n",
    });
    const pnpmCfg = loadConfig(pnpmMono);
    expect(pnpmCfg.sourceRoots).toEqual(["apps/web/src", "packages/core/src"]);
    expect(scanWorkingTree(pnpmMono, pnpmCfg).findings).toHaveLength(0);

    const npmMono = makeTempRepo({
      "package.json": JSON.stringify({ workspaces: ["libs/*"] }),
      "libs/alpha/package.json": '{"name":"alpha"}\n',
      "libs/alpha/index.ts": "export const alpha = 1;\n",
    });
    const npmCfg = loadConfig(npmMono);
    expect(npmCfg.sourceRoots).toEqual(["libs/alpha"]);
    expect(scanWorkingTree(npmMono, npmCfg).findings).toHaveLength(0);
  });

  it("handles text and JSON outputs across check, init, explain, doctor, gates, and error exit codes", () => {
    const repo = makeTempRepo({
      "package.json": JSON.stringify({ name: "sample" }),
      "pnpm-lock.yaml": "lockfileVersion: '9.0'\nimporters:\n  .:\n    dependencies: {}\n",
      "src/index.ts": "export const value = 42;\n",
      "src/Legacy.svelte": "<p>hi</p>\n",
      "junit.xml": `<testsuites><testsuite name="u" tests="1"><testcase name="ok"/></testsuite></testsuites>`,
      "mutation.json": JSON.stringify({
        files: {
          "src/index.ts": {
            source: "export const value = 42;\n",
            mutants: [{ id: "0", status: "Killed" }],
          },
        },
      }),
    });

    const out: string[] = [];
    const errOut: string[] = [];
    vi.spyOn(console, "log").mockImplementation((msg: unknown) => {
      out.push(String(msg));
    });
    vi.spyOn(console, "error").mockImplementation((msg: unknown) => {
      errOut.push(String(msg));
    });

    expect(main([])).toBe(2);
    expect(main(["--help"])).toBe(0);
    expect(main(["--version"])).toBe(0);
    expect(main(["bogus"])).toBe(2);
    expect(main(["explain"])).toBe(0);
    expect(main(["explain", "--json"])).toBe(0);
    expect(main(["explain", "no-raw-use-effect"])).toBe(0);
    expect(main(["explain", "no-raw-use-effect", "--json"])).toBe(0);
    expect(main(["explain", "does-not-exist"])).toBe(2);
    expect(main(["doctor", repo])).toBe(0);
    expect(main(["doctor", repo, "--json"])).toBe(0);
    expect(main(["init", repo, "--dry-run"])).toBe(0);
    expect(main(["init", repo, "--dry-run", "--json"])).toBe(0);
    expect(main(["init", repo])).toBe(0);
    expect(main(["init", repo])).toBe(0);

    expect(
      main([
        "check",
        repo,
        "--junit",
        "junit.xml",
        "--min-tests",
        "1",
        "--stryker-report",
        "mutation.json",
        "--stryker-min-score",
        "0.8",
      ]),
    ).toBe(0);
    expect(out.join("\n")).toContain("unsupported source file");

    fs.writeFileSync(
      path.join(repo, "slop-guard.toml"),
      '[ts]\nrequired_version = ">=9.9.9"\n',
      "utf8",
    );
    expect(main(["check", repo])).toBe(1);

    out.length = 0;
    expect(main(["check", repo, "--json"])).toBe(1);
    const parsed: unknown = JSON.parse(out.join("\n"));
    expect(parsed).toMatchObject({
      ok: false,
      violations: [expect.objectContaining({ rule: "engine-version-mismatch" })],
    });

    expect(main(["check", repo, "--policy-ref", "bad-ref"])).toBe(2);
    expect(errOut.join("\n")).toContain("--policy-ref was removed");

    const badConfigRepo = makeTempRepo({
      "slop-guard.toml": "[ts]\nmax_file_loc = 0\n",
      "src/index.ts": "export const x = 1;\n",
    });
    expect(main(["check", badConfigRepo])).toBe(2);

    const badWaiverRepo = makeTempRepo({
      "slop-guard.toml": "[ts]\n",
      "waivers.toml": '[[waiver]]\nrule = "no-comments"\n',
      "src/index.ts": "export const x = 1;\n",
    });
    expect(main(["check", badWaiverRepo])).toBe(2);
  });
});

it("refuses linked and dangling init destinations before writing any output", () => {
  const outside = makeTempRepo({ "policy.toml": "[python]\n" });
  for (const link of [
    "slop-guard.toml",
    ".github",
    ".github/workflows",
    ".github/workflows/slop-guard-ts.yml",
  ]) {
    const root = makeTempRepo({ "src/a.ts": "export {};" });
    const dest = path.join(root, link);
    fs.mkdirSync(path.dirname(dest), { recursive: true });
    fs.symlinkSync(link === "slop-guard.toml" ? path.join(outside, "policy.toml") : outside, dest);
    for (const dryRun of [true, false]) {
      expect(() => applyInit(root, { includeGithub: true, dryRun })).toThrow(/symlink/);
    }
    fs.unlinkSync(dest);
    fs.symlinkSync(path.join(outside, "missing"), dest);
    expect(() => applyInit(root, { includeGithub: true })).toThrow(/symlink/);
    fs.unlinkSync(dest);
    expect(fs.existsSync(path.join(root, "slop-guard.toml"))).toBe(false);
  }
  expect(fs.readdirSync(outside)).toEqual(["policy.toml"]);
  expect(fs.readFileSync(path.join(outside, "policy.toml"), "utf8")).toBe("[python]\n");
});

it("atomically replaces a regular polyglot policy without mutating hard links", () => {
  const root = makeTempRepo({ "slop-guard.toml": "[python]\n" });
  fs.linkSync(path.join(root, "slop-guard.toml"), path.join(root, "original"));
  applyInit(root);
  expect(fs.readFileSync(path.join(root, "original"), "utf8")).toBe("[python]\n");
  expect(fs.readFileSync(path.join(root, "slop-guard.toml"), "utf8")).toContain("[ts]");
});

it("rejects init targets below a symlinked parent", () => {
  const outer = makeTempRepo({});
  const real = makeTempRepo({ "nested/src/a.ts": "export {};" });
  fs.symlinkSync(real, path.join(outer, "link"));
  expect(() => applyInit(path.join(outer, "link/nested"), { includeGithub: true })).toThrow(
    /symlink/,
  );
  expect(fs.readdirSync(path.join(real, "nested"))).toEqual(["src"]);
});

it("uses the released action pin in generated and reference workflows", () => {
  const root = makeTempRepo({ "src/a.ts": "export {};" });
  applyInit(root, { includeGithub: true });
  const expected = "daniel-ballance/slop-guard/ts@4a0660983b4987a537a64f4a4d12160fcb648abf";
  for (const file of [
    path.join(root, ".github/workflows/slop-guard-ts.yml"),
    path.resolve(import.meta.dirname, "../../reference-ts/.github/workflows/ci.yml"),
  ]) {
    const workflow = fs.readFileSync(file, "utf8");
    expect(workflow).toContain(expected);
    expect(workflow).toContain(
      "base-ref: ${{ github.event.pull_request.base.sha || (!github.event.created && github.event.before) || '' }}",
    );
    expect(workflow).not.toContain("protect-configs:");
    expect(workflow).not.toContain("allow-config-changes:");
  }
});

it("protects the packaged composite action in the scanner policy", () => {
  expect(loadConfig(path.resolve(import.meta.dirname, "..")).protectedPaths).toContain(
    "action.yml",
  );
});

it("initializes exact shipped sources, tracked tool configs and compiler-excluded raw declarations", () => {
  const root = makeTempRepo({
    "package.json": '{"files":["utils.d.ts"],"bin":"cli.js"}',
    "utils.d.ts": "export declare const n:number;",
    "cli.js": "export const bad=eval('42');",
    "tsconfig.json": '{"exclude":["src/editor/assets"]}',
    "eslint.config.js": "export default [];",
    ".prettierrc": "{}",
    "biome.jsonc": "{}",
    "src/biome.json": "{}",
    "type-tests/node/tsconfig.json": "{}",
    "src/a.ts": 'import raw from "./editor/assets/index.d.ts?raw";export const types=raw;',
    "src/editor/assets/index.d.ts": "type Broken = 0extends1;",
    "src/editor/assets/other.ts": "export const value:any=1;",
  });
  execFileSync("git", ["init", "-q"], { cwd: root });
  execFileSync("git", ["add", "."], { cwd: root });
  fs.writeFileSync(path.join(root, "src/tsconfig.json"), "{}");
  fs.writeFileSync(path.join(root, "biome.json"), "{}");
  applyInit(root);
  const config = loadConfig(root);
  expect(config.sourceRoots).toEqual(expect.arrayContaining(["src", "cli.js", "utils.d.ts"]));
  expect(config.explicitToolConfigs).toEqual([
    ".prettierrc",
    "biome.jsonc",
    "eslint.config.js",
    "type-tests/node/tsconfig.json",
  ]);
  expect(config.excludePaths).toContain("src/editor/assets/index.d.ts");
  expect(config.protectedPaths).toContain("src/editor/assets/index.d.ts");
  const hits = scanWorkingTree(root, config).findings;
  expect(
    hits
      .filter((f) => f.blocking)
      .map((f) => f.path)
      .toSorted(),
  ).toEqual(["biome.json", "src/biome.json", "src/tsconfig.json"]);
  expect(hits.map((f) => f.rule)).toEqual(
    expect.arrayContaining(["no-dynamic-eval-outside-shims", "no-any-outside-shims"]),
  );
  fs.writeFileSync(path.join(root, "src/a.ts"), 'import "./editor/assets/index.d.ts";');
  expect(scanWorkingTree(root, config).findings.map((f) => f.rule)).toContain("syntax-error");
});

it("warns in doctor for removed rules in disabled_rules and keeps REMOVED_RULES disjoint from RULE_CATALOG", () => {
  for (const rule of REMOVED_RULES) {
    expect(rule in RULE_CATALOG).toBe(false);
  }
  const withRemoved = makeTempRepo({
    "package.json": '{"name":"demo"}',
    "src/index.ts": "export const x = 1;\n",
    "slop-guard.toml":
      '[ts]\nsource_roots = ["src"]\ndisabled_rules = ["shim-budget-exceeded", "max-file-loc"]\n',
  });
  const report = runDoctor(withRemoved);
  expect(report.warnings).toEqual([
    "Removed rule 'shim-budget-exceeded' in disabled_rules; remove this entry. Shim retirement checks still apply.",
  ]);
  const lines: string[] = [];
  const spy = vi.spyOn(console, "log").mockImplementation((msg: unknown) => {
    lines.push(String(msg));
  });
  try {
    expect(main(["doctor", withRemoved])).toBe(0);
    expect(lines.join("\n")).toContain(
      "warning:         Removed rule 'shim-budget-exceeded' in disabled_rules; remove this entry. Shim retirement checks still apply.",
    );
    lines.length = 0;
    expect(main(["doctor", withRemoved, "--json"])).toBe(0);
    const parsed: unknown = JSON.parse(lines.join("\n"));
    expect(parsed).toMatchObject({ warnings: report.warnings });
  } finally {
    spy.mockRestore();
  }
  const clean = makeTempRepo({
    "package.json": '{"name":"demo"}',
    "src/index.ts": "export const x = 1;\n",
    "slop-guard.toml": '[ts]\nsource_roots = ["src"]\ndisabled_rules = ["max-file-loc"]\n',
  });
  expect(runDoctor(clean).warnings).toEqual([]);
});
