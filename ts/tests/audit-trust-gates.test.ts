import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import {
  applyInit,
  evaluateCheck,
  evaluateJunitXml,
  evaluateStrykerReport,
  GitTrustError,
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

function writeFiles(root: string, files: Record<string, string>): void {
  for (const [rel, content] of Object.entries(files)) {
    const abs = path.join(root, rel);
    fs.mkdirSync(path.dirname(abs), { recursive: true });
    fs.writeFileSync(abs, content, "utf8");
  }
}

function git(root: string, args: readonly string[]): string {
  return execFileSync("git", [...args], { cwd: root, encoding: "utf8" }).trim();
}

function initGitRepo(root: string): void {
  git(root, ["init", "-q"]);
  git(root, ["config", "user.email", "audit@example.com"]);
  git(root, ["config", "user.name", "Audit"]);
}

function makeAnonClass(methods: number): string {
  return `export const C = class { ${Array.from({ length: methods }, (_, i) => `m${String(i)}() { return ${String(i)}; }`).join(" ")} };`;
}

afterEach(() => {
  while (tempDirs.length > 0) {
    const dir = tempDirs.pop();
    if (dir !== undefined) {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  }
});

describe("audit P0/P1 trust boundary, discovery, and config hardening", () => {
  it("blocks embedded git repos without executing fsmonitor and keeps .git/index read-only", () => {
    const root = makeTempDir("sg-ts-embedded-git-");
    initGitRepo(root);
    const markerPath = path.join(root, "rce-marker.txt");
    const hookScript = path.join(root, "evil-hook.sh");
    fs.writeFileSync(hookScript, `#!/bin/sh\necho PWNED > "${markerPath}"\n`, { mode: 0o755 });
    writeFiles(root, {
      "src/app.ts": "export const ok = 1;\n",
      "svc/src/index.ts": "export const value = 1;\n",
      "svc/HEAD": "ref: refs/heads/main\n",
      "svc/config": `[core]\n\tbare = false\n\tworktree = .\n\tfsmonitor = ${hookScript}\n`,
      "svc/objects/keep": "",
      "svc/refs/keep": "",
    });
    git(root, ["add", "src/app.ts"]);
    git(root, ["commit", "-q", "-m", "init"]);

    const indexBefore = fs.readFileSync(path.join(root, ".git/index"));
    const report = scanWorkingTree(root, loadConfig(root));
    expect(fs.existsSync(markerPath)).toBe(false);
    expect(report.findings.some((f) => f.rule === "no-embedded-git-repo" && f.path === "svc")).toBe(
      true,
    );

    const checkRes = evaluateCheck(root, loadConfig(root), { baseRef: "HEAD" });
    expect(checkRes.ok).toBe(false);
    expect(fs.existsSync(markerPath)).toBe(false);
    expect(fs.readFileSync(path.join(root, ".git/index")).equals(indexBefore)).toBe(true);
  });

  it("closes hidden-file bypasses: root-anchored excludes, symlinks, shim JS, colocated tests, src->tests", () => {
    const root = makeTempDir("sg-ts-hidden-files-");
    initGitRepo(root);
    const outside = makeTempDir("sg-ts-outside-");
    writeFiles(outside, { "escape.ts": "export const leaked: any = 1;\n" });
    writeFiles(root, {
      "slop-guard.toml":
        '[ts]\nsource_roots = ["src"]\ntest_roots = ["tests"]\nshim_paths = ["src/_shims"]\n',
      "src/build/slop.ts": "export const badBuild: any = 1;\n",
      "src/reports/slop.ts": "export const badReport: any = 1;\n",
      "src/_shims/bad.js": "export const x = eval('1');\n",
      "src/svc/colocated.test.ts": 'import { it } from "vitest";\nit.skip("x", () => {});\n',
      "src/app.ts":
        'import { helper } from "../tests/support/impl.ts";\nexport const v = helper();\n',
      "tests/support/impl.ts": "export function helper(): number { return 1; }\n",
      "stash/secret.ts": "export const hidden: any = 1;\n",
    });
    fs.symlinkSync(path.join(root, "stash"), path.join(root, "src/linked-dir"));
    fs.symlinkSync(path.join(outside, "escape.ts"), path.join(root, "src/escape.ts"));

    const report = scanWorkingTree(root, loadConfig(root));
    const byPathRule = new Set(report.findings.map((f) => `${f.path}:${f.rule}`));
    expect(byPathRule.has("src/build/slop.ts:no-any-outside-shims")).toBe(true);
    expect(byPathRule.has("src/reports/slop.ts:no-any-outside-shims")).toBe(true);
    expect(byPathRule.has("src/_shims/bad.js:no-untyped-js-in-src")).toBe(true);
    expect(byPathRule.has("src/svc/colocated.test.ts:no-unapproved-test-skip")).toBe(true);
    expect(byPathRule.has("src/app.ts:layer-boundary-violation")).toBe(true);
    expect(byPathRule.has("src/linked-dir:escaping-symlink")).toBe(true);
    expect(byPathRule.has("src/escape.ts:escaping-symlink")).toBe(true);

    const linkedRootRepo = makeTempDir("sg-ts-linked-root-");
    fs.symlinkSync(outside, path.join(linkedRootRepo, "src"));
    const linkedReport = scanWorkingTree(linkedRootRepo, loadConfig(linkedRootRepo));
    expect(
      linkedReport.findings.some((f) => f.rule === "escaping-symlink" && f.path === "src"),
    ).toBe(true);
  });

  it("enforces shadow configs across nested dirs/symlinks, rejects config typos, and requires --base with --protect-configs", () => {
    expect(() => parseConfigText('[ts]\ndomain_pathz = ["src/domain"]\n')).toThrow(
      /Unknown configuration key/,
    );
    expect(() => parseConfigText('ts = "oops"\n')).toThrow(/must be a TOML table/);
    expect(() =>
      parseConfigText("[ts]\n", {
        waiversText:
          '[[waiver]]\nrule = "no-comments"\npath = "src"\nreason = "x"\nexpires = "2099-99-99"\n',
      }),
    ).toThrow(/Waiver entry missing valid/);

    const root = makeTempDir("sg-ts-shadows-");
    writeFiles(root, {
      "package.json": '{"name":"demo"}\n',
      "tsconfig.json": "{}\n",
      "src/app.ts": "export const ok = 1;\n",
      "src/tsconfig-ci.json": "{}\n",
      "packages/app/.oxlintrc.json": "{}\n",
      "tools/.oxlintrc.json": "{}\n",
      ".eslintignore": "src/\n",
      ".prettierignore": "src/\n",
      "vitest.workspace.ts": "export default [];\n",
      "stryker.conf.json": "{}\n",
      "jest.config.ts": "export default {};\n",
      ".c8rc.json": "{}\n",
      ".nycrc": "{}\n",
    });
    fs.symlinkSync(path.join(root, "tsconfig.json"), path.join(root, "src/tsconfig.json"));

    const cfg = loadConfig(root);
    const report = scanWorkingTree(root, cfg);
    const shadows = new Set(
      report.findings.filter((f) => f.rule === "no-shadow-tool-config").map((f) => f.path),
    );
    for (const expected of [
      "src/tsconfig.json",
      "src/tsconfig-ci.json",
      "packages/app/.oxlintrc.json",
      "tools/.oxlintrc.json",
      ".eslintignore",
      ".prettierignore",
      "vitest.workspace.ts",
      "stryker.conf.json",
      "jest.config.ts",
      ".c8rc.json",
      ".nycrc",
    ]) {
      expect(shadows.has(expected)).toBe(true);
    }
    expect(() => evaluateCheck(root, cfg, { protectConfigs: true })).toThrow(GitTrustError);
  });

  it("catches renamed protected configs, repo-wide .github edits from subdirs, and immutable workspace discovery under --base", () => {
    const root = makeTempDir("sg-ts-protect-");
    initGitRepo(root);
    writeFiles(root, {
      ".github/workflows/ci.yml": "name: ci\n",
      "package.json": '{"workspaces":["packages/*"]}\n',
      "pnpm-lock.yaml": "lockfileVersion: '9.0'\nimporters:\n  .:\n    dependencies: {}\n",
      "tsconfig.json": "{}\n",
      "packages/a/package.json": '{"name":"a"}\n',
      "packages/a/index.ts": "export const x = 1;\n",
      "svc/tsconfig.json": "{}\n",
      "svc/src/index.ts": "export const svc = 1;\n",
    });
    git(root, ["add", "."]);
    git(root, ["commit", "-q", "-m", "base"]);
    const baseSha = git(root, ["rev-parse", "HEAD"]);

    fs.renameSync(path.join(root, "tsconfig.json"), path.join(root, "old-tsconfig.json"));
    fs.writeFileSync(path.join(root, ".github/workflows/ci.yml"), "name: tampered\n", "utf8");
    fs.writeFileSync(
      path.join(root, "pnpm-lock.yaml"),
      "lockfileVersion: '9.0'\nimporters: {}\n",
      "utf8",
    );
    writeFiles(root, {
      "packages/a/index.ts": "export const x: any = 1;\n",
      "packages/a/src/x.ts": "export const x = 1;\n",
    });

    const policyCfg = loadConfig(root, baseSha);
    expect(policyCfg.sourceRoots).toContain("packages/a");
    const resRoot = evaluateCheck(root, policyCfg, { baseRef: baseSha, protectConfigs: true });
    expect(resRoot.ok).toBe(false);
    const protPaths = new Set(
      resRoot.violations.filter((v) => v.rule === "protected-config-modified").map((v) => v.path),
    );
    expect(protPaths.has("tsconfig.json")).toBe(true);
    expect(protPaths.has("pnpm-lock.yaml")).toBe(true);
    expect(protPaths.has(".github/workflows/ci.yml")).toBe(true);
    expect(
      resRoot.violations.some(
        (v) => v.path === "packages/a/index.ts" && v.rule === "no-any-outside-shims",
      ),
    ).toBe(true);

    const svcRoot = path.join(root, "svc");
    const svcRes = evaluateCheck(svcRoot, loadConfig(svcRoot, baseSha), {
      baseRef: baseSha,
      protectConfigs: true,
    });
    expect(
      svcRes.violations.some(
        (v) => v.rule === "protected-config-modified" && v.path === "../.github/workflows/ci.yml",
      ),
    ).toBe(true);
  });
});

describe("audit P1/P2 gates, lockfiles, shims, ratchet accuracy, and CLI", () => {
  it("rejects malformed JUnit XML and forged Stryker JSON reports", () => {
    const dir = makeTempDir("sg-ts-gates-audit-");
    const badJunitFixtures: Record<string, string> = {
      "unclosed.xml": "<testsuite><testcase/>",
      "mismatch.xml":
        '<testsuites tests="9"><testsuite tests="1" skipped="1" errors="1"><testcase name="a"/></testsuite></testsuites>',
      "suite-error.xml":
        '<testsuite tests="1" errors="1"><error message="crash"/><testcase name="a"/></testsuite>',
      "header-fail.xml":
        '<testsuites failures="3"><testsuite tests="1"><testcase name="a"/></testsuite></testsuites>',
      "attr-skipped.xml": '<testsuite tests="1"><testcase name="a" status="skipped"/></testsuite>',
      "attr-notrun.xml": '<testsuite tests="1"><testcase name="a" status="notrun"/></testsuite>',
      "caps-skip.xml": '<testsuite tests="1"><testcase name="a"><Skipped/></testcase></testsuite>',
      "ns-fail.xml":
        '<testsuite tests="1"><testcase name="a"><j:failure message="x"/></testcase></testsuite>',
      "flaky.xml": '<testsuite tests="1"><testcase name="a"><flakyFailure/></testcase></testsuite>',
      "dup.xml":
        '<testsuite tests="2"><testcase name="a" classname="s"/><testcase name="a" classname="s"/></testsuite>',
    };
    writeFiles(dir, badJunitFixtures);
    for (const file of Object.keys(badJunitFixtures)) {
      const res = evaluateJunitXml(path.join(dir, file), 1);
      expect({ file, count: res.findings.length }).toMatchObject({ file });
      expect(res.findings.length).toBeGreaterThan(0);
    }

    const cfg = parseConfigText('[ts]\ndomain_paths = ["src/domain"]\n');
    writeFiles(dir, {
      "src/domain/order.ts": "export const add = (a: number, b: number) => a + b;\n",
    });
    const badStrykerCases: readonly [string, string, number][] = [
      [
        "proto.json",
        JSON.stringify({
          files: {
            "src/domain/order.ts": {
              mutants: [
                { id: "0", status: "Survived" },
                { id: "1", status: "constructor" },
              ],
            },
          },
        }),
        0.8,
      ],
      [
        "null-entry.json",
        JSON.stringify({
          files: {
            "src/domain/order.ts": null,
            "src/other.ts": { mutants: [{ id: "2", status: "Killed" }] },
          },
        }),
        0.8,
      ],
      [
        "empty-mutants.json",
        JSON.stringify({
          files: {
            "src/domain/order.ts": { mutants: [] },
            "src/other.ts": { mutants: [{ id: "3", status: "Killed" }] },
          },
        }),
        0.8,
      ],
      [
        "missing-status.json",
        JSON.stringify({
          files: {
            "src/domain/order.ts": { mutants: [{ id: "4", status: "Killed" }, { id: "bad" }] },
          },
        }),
        0.8,
      ],
      [
        "timeout-only.json",
        JSON.stringify({
          files: { "src/domain/order.ts": { mutants: [{ id: "5", status: "Timeout" }] } },
        }),
        0.8,
      ],
      [
        "suffix-spoof.json",
        JSON.stringify({
          files: { "vendor/src/domain/order.ts": { mutants: [{ id: "6", status: "Killed" }] } },
        }),
        0.8,
      ],
      [
        "stale-source.json",
        JSON.stringify({
          files: {
            "src/domain/order.ts": {
              source: "export const stale = 0;\n",
              mutants: [{ id: "7", status: "Killed" }],
            },
          },
        }),
        0.8,
      ],
      [
        "zero-floor.json",
        JSON.stringify({
          files: { "src/domain/order.ts": { mutants: [{ id: "8", status: "Killed" }] } },
        }),
        0,
      ],
    ];
    for (const [name, content, floor] of badStrykerCases) {
      const p = path.join(dir, name);
      fs.writeFileSync(p, content, "utf8");
      const res = evaluateStrykerReport(p, floor, cfg, ["src/domain/order.ts"], dir);
      expect({ name, rejected: res.findings.length > 0 }).toEqual({ name, rejected: true });
    }
  });

  it("enforces npm workspace nearest lockfile, dual-lockfile conflict, and tightened shim rules", () => {
    const npmRoot = makeTempDir("sg-ts-npm-ws-");
    writeFiles(npmRoot, {
      "slop-guard.toml":
        '[ts]\nsource_roots = ["pkg/src"]\nshim_paths = ["pkg/src/_shims"]\nmax_shim_files = 10\n',
      "package-lock.json": JSON.stringify({
        lockfileVersion: 3,
        packages: {
          "node_modules/x": { version: "1.0.0" },
          pkg: { dependencies: { x: "2.0.0" } },
          "pkg/node_modules/x": { version: "2.0.0" },
        },
      }),
      "pkg/src/_shims/index.ts": 'export * from "./../domain/order.ts";\n',
      "pkg/src/_shims/expired.ts":
        "/**\n * SHIM(x): Upstream parser drops empty fields on v1.\n * Remove when: x >= 2.0.0\n */\nexport const a = 1;\n",
      "pkg/src/_shims/eq-bad.ts":
        "/**\n * SHIM(x): Upstream parser drops empty fields on v1.\n * Remove when: x == 0.0.1\n */\nexport const b = 1;\n",
      "pkg/src/_shims/vague.ts":
        "/**\n * SHIM(x): todo fix later please\n * Remove when: review-by: 2026-99-99\n */\nexport const c = 1;\n",
      "pkg/src/_shims/far-future.ts":
        "/**\n * SHIM(x): Upstream parser drops empty fields on v1.\n * Remove when: review-by: 9999-12-31\n */\nexport const d = 1;\n",
      "pkg/src/_shims/swallow.ts":
        "/**\n * SHIM(x):\n * Remove when: x >= 3.0.0\n */\nexport const e = 1;\n",
    });
    const res = scanWorkingTree(npmRoot, loadConfig(npmRoot), "2026-12-16");
    const byFileRule = new Set(res.findings.map((f) => `${f.path}:${f.rule}`));
    expect(byFileRule.has("pkg/src/_shims/index.ts:shim-index-exports-only")).toBe(true);
    expect(byFileRule.has("pkg/src/_shims/expired.ts:shim-retirement-due")).toBe(true);
    expect(byFileRule.has("pkg/src/_shims/eq-bad.ts:shim-missing-remove-when")).toBe(true);
    expect(byFileRule.has("pkg/src/_shims/vague.ts:shim-invalid-reason")).toBe(true);
    expect(byFileRule.has("pkg/src/_shims/vague.ts:shim-missing-remove-when")).toBe(true);
    expect(byFileRule.has("pkg/src/_shims/far-future.ts:shim-missing-remove-when")).toBe(true);
    expect(byFileRule.has("pkg/src/_shims/swallow.ts:shim-missing-tag")).toBe(true);

    const dualRoot = makeTempDir("sg-ts-dual-lock-");
    writeFiles(dualRoot, {
      "pnpm-lock.yaml":
        "lockfileVersion: '9.0'\nimporters:\n  .:\n    dependencies:\n      x:\n        version: 1.0.0\n    devDependencies:\n      x:\n        version: 2.0.0\n",
      "package-lock.json": '{"lockfileVersion":3,"packages":{}}\n',
      "src/app.ts": "export const ok = 1;\n",
    });
    const dualRes = scanWorkingTree(dualRoot, loadConfig(dualRoot));
    expect(dualRes.findings.some((f) => f.rule === "conflicting-lockfiles")).toBe(true);
    fs.rmSync(path.join(dualRoot, "package-lock.json"));
    writeFiles(dualRoot, {
      "slop-guard.toml": '[ts]\nshim_paths = ["src/_shims"]\n',
      "src/_shims/conflict.ts":
        "/**\n * SHIM(x): Upstream issue requires wrapper until fix.\n * Remove when: x >= 3.0.0\n */\nexport const v = 1;\n",
    });
    const conflictGroupRes = scanWorkingTree(dualRoot, loadConfig(dualRoot));
    expect(conflictGroupRes.findings.some((f) => f.rule === "shim-unknown-package")).toBe(true);
  });

  it("keeps anonymous ratchet identities line-stable, enforces 1-to-1 class ceilings, fixes resolvedCount, and validates CLI/init/doctor", () => {
    const root = makeTempDir("sg-ts-ratchet-p2-");
    initGitRepo(root);
    const bigCallback = `export function outer() {\n  return [1].map(() => {\n${Array.from({ length: 12 }, (_, i) => `    const v${String(i)} = ${String(i)};`).join("\n")}\n    return v0;\n  });\n}\n`;
    writeFiles(root, {
      "slop-guard.toml": "[ts]\nmax_function_loc = 8\nmax_public_methods = 1\n",
      "src/cb.ts": bigCallback,
      "src/cls.ts": `${makeAnonClass(2)}\n`,
    });
    git(root, ["add", "."]);
    git(root, ["commit", "-q", "-m", "base"]);
    const baseSha = git(root, ["rev-parse", "HEAD"]);

    fs.writeFileSync(path.join(root, "src/cb.ts"), `\n\n${bigCallback}`, "utf8");
    const shifted = evaluateCheck(root, loadConfig(root), { baseRef: baseSha });
    expect(shifted.ok).toBe(true);

    fs.writeFileSync(
      path.join(root, "src/cls.ts"),
      `${makeAnonClass(2)}\n${makeAnonClass(2).replace("C =", "D =")}\n`,
      "utf8",
    );
    const secondAnon = evaluateCheck(root, loadConfig(root), { baseRef: baseSha });
    expect(secondAnon.ok).toBe(false);
    expect(secondAnon.violations.some((v) => v.rule === "max-class-methods")).toBe(true);

    fs.writeFileSync(path.join(root, "src/cls.ts"), `${makeAnonClass(3)}\n`, "utf8");
    const grown = evaluateCheck(root, loadConfig(root), { baseRef: baseSha });
    expect(grown.ok).toBe(false);
    expect(grown.resolvedCount).toBe(0);

    expect(main(["check", root, "--junit", "x.xml", "--min-tests", "1e3"])).toBe(2);
    expect(main(["check", root, "--stryker-report", "x.json", "--stryker-min-score", "0"])).toBe(2);

    const reactApp = makeTempDir("sg-ts-react-doc-");
    writeFiles(reactApp, {
      "package.json": '{"dependencies":{"react":"^19.0.0"}}\n',
      "src/index.ts": "export const ok = 1;\n",
    });
    const doc = runDoctor(reactApp);
    expect(doc.reactDetected).toBe(true);
    expect(doc.reactEnabled).toBe(false);
    applyInit(reactApp, { includeGithub: true });
    const wf = fs.readFileSync(path.join(reactApp, ".github/workflows/slop-guard-ts.yml"), "utf8");
    expect(wf).not.toContain("uses: ./ts");
    expect(wf).toMatch(/pnpm\/action-setup@[0-9a-f]{40}/);
    expect(wf).toContain("daniel-ballance/slop-guard/ts@");
  });
});
