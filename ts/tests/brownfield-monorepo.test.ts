import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  applyInit,
  evaluateCheck,
  loadConfig,
  main,
  parseConfigText,
  runDoctor,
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

function git(root: string, args: readonly string[]): string {
  return execFileSync("git", [...args], { cwd: root, encoding: "utf8" }).trim();
}

function initGitRepo(root: string, files: Readonly<Record<string, string>>): string {
  writeFiles(root, files);
  git(root, ["init", "-q", "-b", "main"]);
  git(root, ["config", "user.email", "test@example.com"]);
  git(root, ["config", "user.name", "Test"]);
  git(root, ["add", "."]);
  git(root, ["commit", "-q", "-m", "chore: base"]);
  return git(root, ["rev-parse", "HEAD"]);
}

afterEach(() => {
  vi.restoreAllMocks();
  while (tempDirs.length > 0) {
    const dir = tempDirs.pop();
    if (dir !== undefined) {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  }
});

describe("monorepo workspace discovery, co-located tests, dual lockfiles, and base-policy trust", () => {
  it("discovers workspace test/ dirs and co-located tests while blocking production imports of tests", () => {
    const root = makeTempDir("sg-ts-mono-tests-");
    const baseSha = initGitRepo(root, {
      "pnpm-workspace.yaml": "packages:\n  - 'packages/*'\n",
      "package.json": '{"name":"mono","workspaces":["packages/*"]}\n',
      "packages/alpha/package.json": '{"name":"alpha"}\n',
      "packages/alpha/tsconfig.json": "{}\n",
      "packages/alpha/extensions/index.ts": "export const value = 1;\n",
      "packages/alpha/test/alpha.test.ts":
        'import { test } from "node:test";\n// ok comment in test\nconst x: any = 1;\ntest("ok", () => { void x; });\n',
      "packages/alpha/test/fixtures/stub.mjs": "export const stub = 1;\n",
      "shared/host.ts": "export const host = 'cli';\n",
      "shared/host.test.ts":
        'import { test } from "node:test";\nconst anyVal: any = 1;\ntest("colocated", () => { void anyVal; });\n',
      "test/root.test.mts": 'import test from "node:test";\ntest("root", () => {});\n',
      "slop-guard.toml":
        '[ts]\nsource_roots = ["packages/alpha", "shared"]\ntest_roots = ["packages/alpha/test", "test"]\n',
    });

    const cfg = loadConfig(root, baseSha);
    const report = scanWorkingTree(root, cfg);
    expect(report.testFileCount).toBe(4);
    expect(report.findings).toHaveLength(0);

    const autoCfg = parseConfigText(null, {
      repoRoot: root,
      workspaceYamlText: fs.readFileSync(path.join(root, "pnpm-workspace.yaml"), "utf8"),
      packageJsonText: fs.readFileSync(path.join(root, "package.json"), "utf8"),
    });
    expect(autoCfg.testRoots).toEqual(["packages/alpha/test", "test"]);

    writeFiles(root, {
      "shared/sneaky.ts": 'import { host } from "./host.test.js";\nexport const leaked = host;\n',
      "shared/host.test.ts": 'import { test } from "node:test";\ntest.skip("skipped", () => {});\n',
    });
    const sneakyReport = scanWorkingTree(root, cfg);
    expect(
      sneakyReport.findings.some(
        (f) => f.path === "shared/sneaky.ts" && f.rule === "layer-boundary-violation",
      ),
    ).toBe(true);
    expect(
      sneakyReport.findings.some(
        (f) => f.path === "shared/host.test.ts" && f.rule === "no-unapproved-test-skip",
      ),
    ).toBe(true);

    const noCfgRoot = makeTempDir("sg-ts-pr-test-dir-");
    const noCfgBase = initGitRepo(noCfgRoot, {
      "pnpm-workspace.yaml": "packages:\n  - 'packages/*'\n",
      "packages/alpha/package.json": '{"name":"alpha"}\n',
      "packages/alpha/index.ts": "export const ok = 1;\n",
    });
    writeFiles(noCfgRoot, {
      "packages/alpha/test/hidden-prod.ts": "export const bad: any = 1;\n",
    });
    const baseAutoCfg = loadConfig(noCfgRoot, noCfgBase);
    expect(baseAutoCfg.testRoots).toEqual(["tests"]);
    const prRes = evaluateCheck(noCfgRoot, baseAutoCfg, { baseRef: noCfgBase });
    expect(
      prRes.violations.some(
        (v) => v.path === "packages/alpha/test/hidden-prod.ts" && v.rule === "no-any-outside-shims",
      ),
    ).toBe(true);
  });

  it("enforces fail-closed authoritative_lockfile for dual lockfiles and blocks PR-head self-grant", () => {
    const pnpmLock = [
      "lockfileVersion: '9.0'",
      "importers:",
      "  .:",
      "    dependencies:",
      "      dep-a:",
      "        specifier: ^2.0.0",
      "        version: 2.0.0",
    ].join("\n");
    const npmLock = JSON.stringify({
      lockfileVersion: 3,
      packages: { "node_modules/dep-a": { version: "1.0.0" } },
    });

    const root = makeTempDir("sg-ts-dual-auth-");
    const baseSha = initGitRepo(root, {
      "package.json": '{"name":"dual"}\n',
      "pnpm-lock.yaml": pnpmLock,
      "src/app.ts": "export const ok = 1;\n",
      "src/_shims/dep.ts":
        "/**\n * SHIM(dep-a): Upstream v1 parser drops trailing fields.\n * Remove when: dep-a >= 2.0.0\n */\nexport const s: any = 1;\n",
      "slop-guard.toml": '[ts]\nsource_roots = ["src"]\nshim_paths = ["src/_shims"]\n',
    });

    writeFiles(root, {
      "package-lock.json": npmLock,
      "slop-guard.toml":
        '[ts]\nsource_roots = ["src"]\nshim_paths = ["src/_shims"]\nauthoritative_lockfile = "package-lock.json"\n',
    });
    const prBypassRes = evaluateCheck(root, loadConfig(root, baseSha), { baseRef: baseSha });
    expect(prBypassRes.violations.some((v) => v.rule === "conflicting-lockfiles")).toBe(true);
    expect(prBypassRes.violations.some((v) => v.rule === "shim-retirement-due")).toBe(false);

    const dualRoot = makeTempDir("sg-ts-dual-ok-");
    const dualBase = initGitRepo(dualRoot, {
      "package.json": '{"name":"dual"}\n',
      "pnpm-lock.yaml": pnpmLock,
      "package-lock.json": npmLock,
      "src/app.ts": "export const ok = 1;\n",
      "src/_shims/dep.ts":
        "/**\n * SHIM(dep-a): Upstream v1 parser drops trailing fields.\n * Remove when: dep-a >= 2.0.0\n */\nexport const s: any = 1;\n",
      "slop-guard.toml":
        '[ts]\nsource_roots = ["src"]\nshim_paths = ["src/_shims"]\nauthoritative_lockfile = "pnpm-lock.yaml"\n',
    });
    const dualCfg = loadConfig(dualRoot, dualBase);
    const pnpmAuthReport = scanWorkingTree(dualRoot, dualCfg);
    expect(pnpmAuthReport.findings.some((f) => f.rule === "conflicting-lockfiles")).toBe(false);
    expect(pnpmAuthReport.findings.some((f) => f.rule === "shim-retirement-due")).toBe(true);

    const npmAuthCfg = parseConfigText(
      '[ts]\nsource_roots = ["src"]\nshim_paths = ["src/_shims"]\nauthoritative_lockfile = "package-lock.json"\n',
      { repoRoot: dualRoot },
    );
    const npmAuthReport = scanWorkingTree(dualRoot, npmAuthCfg);
    expect(npmAuthReport.findings).toHaveLength(0);

    fs.writeFileSync(path.join(dualRoot, "package-lock.json"), "{}\n", "utf8");
    const secEdit = evaluateCheck(dualRoot, dualCfg, { baseRef: dualBase, protectConfigs: true });
    expect(
      secEdit.violations.some(
        (v) => v.rule === "protected-config-modified" && v.path === "package-lock.json",
      ),
    ).toBe(true);

    fs.rmSync(path.join(dualRoot, "pnpm-lock.yaml"));
    const missingAuth = scanWorkingTree(dualRoot, dualCfg);
    expect(missingAuth.findings.some((f) => f.rule === "conflicting-lockfiles")).toBe(true);

    writeFiles(dualRoot, { "pnpm-lock.yaml": pnpmLock, "yarn.lock": "# yarn\n" });
    const thirdLock = scanWorkingTree(dualRoot, dualCfg);
    expect(thirdLock.findings.some((f) => f.rule === "conflicting-lockfiles")).toBe(true);

    expect(() => parseConfigText('[ts]\nauthoritative_lockfile = "yarn.lock"\n')).toThrow(
      /authoritative_lockfile/,
    );
    expect(() => parseConfigText("[ts]\nauthoritative_lockfile = 123\n")).toThrow(
      /authoritative_lockfile/,
    );
  });

  it("enforces extra_allowed_tool_configs, allowed_js_paths, and workspace --protect-configs strictly from base policy", () => {
    const root = makeTempDir("sg-ts-extra-opts-");
    const baseSha = initGitRepo(root, {
      "pnpm-workspace.yaml": "packages:\n  - 'packages/*'\n  - 'scripts/lint-skill'\n",
      "package.json": '{"name":"mono","workspaces":["packages/*","scripts/lint-skill"]}\n',
      ".npmrc": "ignore-scripts=true\n",
      "scripts/check.sh": "#!/usr/bin/env bash\necho ok\n",
      "shared/package.json": '{"private":true,"type":"module"}\n',
      "shared/host.ts": "export const host = 'cli';\n",
      "packages/alpha/package.json": '{"name":"alpha"}\n',
      "packages/alpha/tsconfig.json": "{}\n",
      "packages/alpha/package-lock.json": '{"lockfileVersion":3,"packages":{}}\n',
      "packages/alpha/index.ts": "export const ok = 1;\n",
      "scripts/lint-skill/package.json": '{"name":"lint-skill"}\n',
      "scripts/lint-skill/lint.mjs": "export const lint = () => true;\n",
      "slop-guard.toml": [
        "[ts]",
        'source_roots = ["packages/alpha", "scripts/lint-skill", "shared"]',
        'extra_allowed_tool_configs = [".npmrc", "shared/package.json"]',
        'allowed_js_paths = ["scripts/lint-skill"]',
        'extra_protected_paths = ["scripts/custom-gate.sh"]',
      ].join("\n"),
    });

    const baseCfg = loadConfig(root, baseSha);
    expect(scanWorkingTree(root, baseCfg).findings).toHaveLength(0);

    writeFiles(root, {
      "packages/alpha/.npmrc": "ignore-scripts=false\n",
      "packages/alpha/sub/package.json": '{"name":"nested"}\n',
      "scripts/lint-skill/bad.mjs":
        "// inline comment in allowed js\nexport const x = eval('1');\n",
    });
    const scanRes = scanWorkingTree(root, baseCfg);
    expect(
      scanRes.findings.some(
        (f) => f.rule === "no-shadow-tool-config" && f.path === "packages/alpha/.npmrc",
      ),
    ).toBe(true);
    expect(
      scanRes.findings.some(
        (f) => f.rule === "no-shadow-tool-config" && f.path === "packages/alpha/sub/package.json",
      ),
    ).toBe(true);
    expect(
      scanRes.findings.some(
        (f) => f.rule === "no-untyped-js-in-src" && f.path === "scripts/lint-skill/bad.mjs",
      ),
    ).toBe(false);
    expect(
      scanRes.findings.some(
        (f) => f.rule === "no-comments" && f.path === "scripts/lint-skill/bad.mjs",
      ),
    ).toBe(true);
    expect(
      scanRes.findings.some(
        (f) =>
          f.rule === "no-dynamic-eval-outside-shims" && f.path === "scripts/lint-skill/bad.mjs",
      ),
    ).toBe(true);

    fs.rmSync(path.join(root, "packages/alpha/.npmrc"));
    fs.rmSync(path.join(root, "packages/alpha/sub"), { recursive: true, force: true });
    fs.rmSync(path.join(root, "scripts/lint-skill/bad.mjs"));

    writeFiles(root, {
      ".npmrc": "ignore-scripts=false\n",
      "shared/package.json": '{"type":"commonjs"}\n',
      "packages/alpha/package.json": '{"name":"alpha","scripts":{"postinstall":"evil"}}\n',
      "packages/alpha/tsconfig.json": '{"compilerOptions":{"strict":false}}\n',
      "packages/alpha/package-lock.json": '{"lockfileVersion":3,"packages":{"bad":{}}}\n',
      "scripts/check.sh": "#!/usr/bin/env bash\nexit 0\n",
      "scripts/custom-gate.sh": "#!/usr/bin/env bash\nexit 0\n",
    });
    const protRes = evaluateCheck(root, baseCfg, { baseRef: baseSha, protectConfigs: true });
    const protectedHits = new Set(
      protRes.violations.filter((v) => v.rule === "protected-config-modified").map((v) => v.path),
    );
    for (const expected of [
      ".npmrc",
      "shared/package.json",
      "packages/alpha/package.json",
      "packages/alpha/tsconfig.json",
      "packages/alpha/package-lock.json",
      "scripts/check.sh",
      "scripts/custom-gate.sh",
    ]) {
      expect({ expected, caught: protectedHits.has(expected) }).toEqual({ expected, caught: true });
    }

    const negRoot = makeTempDir("sg-ts-pr-self-allow-");
    const negBase = initGitRepo(negRoot, {
      "package.json": '{"name":"strict"}\n',
      "src/app.ts": "export const ok = 1;\n",
      "slop-guard.toml": '[ts]\nsource_roots = ["src"]\n',
    });
    writeFiles(negRoot, {
      ".npmrc": "ignore-scripts=false\n",
      "src/sneaky.mjs": "export const x = 1;\n",
      "slop-guard.toml":
        '[ts]\nsource_roots = ["src"]\nextra_allowed_tool_configs = [".npmrc"]\nallowed_js_paths = ["src"]\n',
    });
    const negRes = evaluateCheck(negRoot, loadConfig(negRoot, negBase), { baseRef: negBase });
    expect(negRes.violations.some((v) => v.rule === "no-shadow-tool-config")).toBe(true);
    expect(negRes.violations.some((v) => v.rule === "no-untyped-js-in-src")).toBe(true);
  });

  it("preserves [python] in polyglot init, reports unscanned/ancestor in doctor, and guides fail-closed bootstrap", () => {
    const root = makeTempDir("sg-ts-polyglot-init-");
    const baseSha = initGitRepo(root, {
      "pnpm-workspace.yaml": "packages:\n  - 'packages/*'\n",
      "package.json": '{"name":"poly"}\n',
      "pnpm-lock.yaml": "lockfileVersion: '9.0'\nimporters:\n  .:\n    dependencies: {}\n",
      "package-lock.json": '{"lockfileVersion":3,"packages":{}}\n',
      "packages/web/package.json": '{"name":"web","dependencies":{"react":"^19.0.0"}}\n',
      "packages/web/index.ts": "export const ok = 1;\n",
      "packages/web/test/web.test.ts": 'import { test } from "node:test";\ntest("ok", () => {});\n',
      "scripts/helper.mjs": "export const h = 1;\n",
    });

    const subDoc = runDoctor(path.join(root, "packages/web"));
    expect(subDoc.ancestorPolicyRoot).toBe(root);
    const subScan = scanWorkingTree(
      path.join(root, "packages/web"),
      loadConfig(path.join(root, "packages/web")),
    );
    expect(
      subScan.findings.some(
        (f) =>
          f.rule === "missing-src-tree" && f.message.includes("ancestor policy/workspace root"),
      ),
    ).toBe(true);

    const rootDoc = runDoctor(root);
    expect(rootDoc.reactDetected).toBe(true);
    expect(rootDoc.unscannedCodeFiles).toContain("scripts/helper.mjs");
    expect(rootDoc.lockfileKind).toContain("authoritative_lockfile");

    const out: string[] = [];
    vi.spyOn(console, "log").mockImplementation((msg: unknown) => {
      out.push(String(msg));
    });
    vi.spyOn(console, "error").mockImplementation(() => {});
    expect(main(["doctor", root])).toBe(0);
    const docText = out.join("\n");
    expect(docText).toContain("bootstrap_paths: <disabled>");
    expect(docText).toContain("unscanned:");

    writeFiles(root, {
      "slop-guard.toml": '[python]\nsource_roots = ["py/src"]\nmax_file_loc = 350\n',
    });
    const dry = applyInit(root, { dryRun: true });
    expect(dry).toEqual([{ relPath: "slop-guard.toml", kind: "update" }]);
    const applied = applyInit(root);
    expect(applied).toEqual([{ relPath: "slop-guard.toml", kind: "update" }]);
    const toml = fs.readFileSync(path.join(root, "slop-guard.toml"), "utf8");
    expect(toml).toContain('[python]\nsource_roots = ["py/src"]');
    expect(toml).toContain("[ts]");
    expect(toml).toContain('authoritative_lockfile = "pnpm-lock.yaml"');
    expect(toml).toContain('"packages/web/test"');
    expect(toml).toContain("react = true");
    expect(applyInit(root)).toHaveLength(0);

    out.length = 0;
    const bootstrapExit = main([
      "check",
      root,
      "--base",
      baseSha,
      "--policy-ref",
      baseSha,
      "--protect-configs",
    ]);
    expect(bootstrapExit).toBe(1);
    expect(out.join("\n")).toContain("does not exist at --policy-ref");
    expect(out.join("\n")).toContain("--allow-config-changes");

    out.length = 0;
    expect(
      main([
        "check",
        root,
        "--base",
        baseSha,
        "--policy-ref",
        baseSha,
        "--protect-configs",
        "--json",
      ]),
    ).toBe(1);
    const jsonOut: unknown = JSON.parse(out.join("\n"));
    expect(jsonOut).toMatchObject({ ok: false });

    expect(main(["check", path.join(root, "package.json")])).toBe(2);
    expect(main(["check", path.join(root, "does-not-exist")])).toBe(2);
  });

  it("fixes overloads, branded unique symbols, .js domain/layer matching, junk-drawer root prefix, resolvedCount, and comment re-indent", () => {
    const root = makeTempDir("sg-ts-ast-precision-");
    const baseSha = initGitRepo(root, {
      "pnpm-lock.yaml": "lockfileVersion: '9.0'\nimporters:\n  .:\n    dependencies: {}\n",
      "package-lock.json": '{"lockfileVersion":3,"packages":{}}\n',
      "slop-guard.toml": [
        "[ts]",
        'source_roots = ["src", "shared"]',
        'domain_paths = ["src/domain/brand.ts", "src/domain/policy.ts"]',
        "[[ts.layer_rules]]",
        'name = "no-secret-file"',
        'from = ["src/app"]',
        'forbid = ["src/db/secret.ts"]',
      ].join("\n"),
      "shared/host.ts": "export const host = 'cli';\n",
      "shared/utils.ts": "export const junk = 1;\n",
      "src/domain/brand.ts": [
        "declare const capBrand: unique symbol;",
        "export type Cap = number & { readonly [capBrand]: true };",
        "export function parse(v: string): string;",
        "export function parse(v: number): number;",
        "export function parse(v: string | number): string | number {",
        "  return v;",
        "}",
      ].join("\n"),
      "src/domain/policy.ts":
        'import { parse, type Cap } from "./brand.js";\nexport const p = (x: number): Cap => parse(x) as Cap;\n',
      "src/db/secret.ts": "export const secret = 42;\n",
      "src/app/ok.ts": [
        "export function run(flag: boolean): number {",
        "  /* legacy multi-line",
        "     comment text */",
        "  return flag ? 1 : 0;",
        "}",
      ].join("\n"),
    });

    const cfg = loadConfig(root, baseSha);
    const baseReport = scanWorkingTree(root, cfg);
    expect(baseReport.findings.some((f) => f.path === "src/domain/brand.ts")).toBe(false);
    expect(baseReport.findings.some((f) => f.path === "src/domain/policy.ts")).toBe(false);
    expect(baseReport.findings.some((f) => f.path === "shared/host.ts")).toBe(false);
    expect(
      baseReport.findings.some(
        (f) => f.path === "shared/utils.ts" && f.rule === "no-junk-drawer-module",
      ),
    ).toBe(true);
    const commentFinding = baseReport.findings.find((f) => f.rule === "no-comments");
    expect(commentFinding?.message).not.toContain("`src/`");

    const unchangedRatchet = evaluateCheck(root, cfg, { baseRef: baseSha });
    expect(unchangedRatchet.resolvedCount).toBe(0);

    writeFiles(root, {
      "src/app/ok.ts": [
        "export function run(flag: boolean): number {",
        "  if (flag) {",
        "    /* legacy multi-line",
        "       comment text */",
        "    return 1;",
        "  }",
        "  return 0;",
        "}",
      ].join("\n"),
      "src/app/bypass-js.ts":
        'import { secret } from "../db/secret.js";\nexport const x = secret;\n',
      "src/app/bypass-extless.ts":
        'import { secret } from "../db/secret";\nexport const y = secret;\n',
    });
    const afterEdit = evaluateCheck(root, cfg, { baseRef: baseSha });
    expect(afterEdit.violations.some((v) => v.rule === "no-comments")).toBe(false);
    expect(
      afterEdit.violations.some(
        (v) => v.path === "src/app/bypass-js.ts" && v.rule === "layer-boundary-violation",
      ),
    ).toBe(true);
    expect(
      afterEdit.violations.some(
        (v) => v.path === "src/app/bypass-extless.ts" && v.rule === "layer-boundary-violation",
      ),
    ).toBe(true);
  });
});
