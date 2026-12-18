import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { parseConfigText, scanWorkingTree } from "../src/index.ts";

const tempDirs: string[] = [];

function makeTempRepo(files: Readonly<Record<string, string>>): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "sg-ts-shims-"));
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

describe("shim quarantine, lockfile resolution, and test-integrity checks", () => {
  it("resolves pnpm-lock v9 importer-scoped versions with peer suffixes and catches retired/mismatched/workspace shims", () => {
    const pnpmLock = [
      "lockfileVersion: '9.0'",
      "importers:",
      "  .:",
      "    dependencies:",
      "      '@scope/lib':",
      "        specifier: ^1.2.0",
      "        version: 1.2.3(react@19.3.1)",
      "      upgraded-pkg:",
      "        specifier: ^2.0.0",
      "        version: 2.1.0",
      "      local-pkg:",
      "        specifier: workspace:*",
      "        version: workspace:*",
    ].join("\n");

    const repo = makeTempRepo({
      "pnpm-lock.yaml": pnpmLock,
      "src/_shims/index.ts":
        "export { ok } from './ok-shim.ts';\nexport { bad } from 'external-pkg';\n",
      "src/_shims/ok-shim.ts": [
        "/**",
        " * SHIM(@scope/lib): Upstream 1.x omits strict export typing for Foo.",
        " * Remove when: @scope/lib >= 2.0.0",
        " */",
        "export const ok: any = 1;",
      ].join("\n"),
      "src/_shims/retired-shim.ts": [
        "/**",
        " * SHIM(upgraded-pkg): Old workaround for v1 parser crash on empty stream.",
        " * Remove when: upgraded-pkg >= 2.0.0",
        " */",
        "export const retired = 1;",
      ].join("\n"),
      "src/_shims/mismatch-shim.ts": [
        "/**",
        " * SHIM(upgraded-pkg): Mismatched package target in remove-when clause.",
        " * Remove when: @scope/lib >= 9.0.0",
        " */",
        "export const mismatch = 1;",
      ].join("\n"),
      "src/_shims/local-shim.ts": [
        "/**",
        " * SHIM(local-pkg): Workspace package cannot use semver lockfile check.",
        " * Remove when: local-pkg >= 1.0.0",
        " */",
        "export const localRef = 1;",
      ].join("\n"),
      "src/rogue.ts":
        "/** SHIM(fake): Unquarantined shim marker in core source. */\nexport const x = 1;\n",
    });

    const config = parseConfigText('[ts]\nshim_paths = ["src/_shims"]\nmax_shim_files = 2\n', {
      repoRoot: repo,
    });
    const report = scanWorkingTree(repo, config, "2026-12-15");
    const rules = report.findings.map((f) => `${f.path}:${f.rule}`);

    expect(rules).toContain("src/_shims/index.ts:shim-index-exports-only");
    expect(rules).toContain("src/_shims/retired-shim.ts:shim-retirement-due");
    expect(rules).toContain("src/_shims/mismatch-shim.ts:shim-package-mismatch");
    expect(rules).toContain("src/_shims/local-shim.ts:shim-unknown-package");
    expect(rules).toContain("src/rogue.ts:shims-must-be-quarantined");
    expect(rules).toContain("src/_shims:shim-budget-exceeded");
    expect(report.findings.some((f) => f.path === "src/_shims/ok-shim.ts")).toBe(false);
  });

  it("supports package-lock.json and rejects yarn.lock for semver retirement", () => {
    const npmRepo = makeTempRepo({
      "package-lock.json": JSON.stringify({
        lockfileVersion: 3,
        packages: {
          "node_modules/some-lib": { version: "1.4.0" },
        },
      }),
      "src/_shims/npm-shim.ts": [
        "/**",
        " * SHIM(some-lib): Upstream v1 omits narrow overload for parse().",
        " * Remove when: some-lib >= 2.0.0",
        " */",
        "export const shim = 1;",
      ].join("\n"),
    });
    const npmConfig = parseConfigText('[ts]\nshim_paths = ["src/_shims"]\n', { repoRoot: npmRepo });
    expect(scanWorkingTree(npmRepo, npmConfig).findings).toHaveLength(0);

    const yarnRepo = makeTempRepo({
      "yarn.lock": "# yarn lockfile v1\n",
      "src/_shims/yarn-shim.ts": [
        "/**",
        " * SHIM(some-lib): Upstream v1 omits narrow overload for parse().",
        " * Remove when: some-lib >= 2.0.0",
        " */",
        "export const shim = 1;",
      ].join("\n"),
    });
    const yarnConfig = parseConfigText('[ts]\nshim_paths = ["src/_shims"]\n', {
      repoRoot: yarnRepo,
    });
    const yarnFindings = scanWorkingTree(yarnRepo, yarnConfig).findings;
    expect(yarnFindings.some((f) => f.rule === "shim-unknown-package")).toBe(true);

    const dateRepo = makeTempRepo({
      "src/_shims/active-date.ts": [
        "/**",
        " * SHIM(custom-tool): Upstream lacks native option for strict mode.",
        " * Remove when: review-by: 2027-01-15",
        " */",
        "export const active = 1;",
      ].join("\n"),
      "src/_shims/expired-date.ts": [
        "/**",
        " * SHIM(custom-tool): Upstream lacks native option for strict mode.",
        " * Remove when: review-by: 2026-01-01",
        " */",
        "export const expired = 1;",
      ].join("\n"),
      "src/_shims/bad-reason.ts": [
        "/**",
        " * SHIM(custom-tool): TBD",
        " */",
        "export const vague = 1;",
      ].join("\n"),
      "src/_shims/no-doc.ts": "export const bare = 1;\n",
    });
    const dateConfig = parseConfigText('[ts]\nshim_paths = ["src/_shims"]\nmax_shim_files = 5\n', {
      repoRoot: dateRepo,
    });
    const dateFindings = scanWorkingTree(dateRepo, dateConfig, "2026-12-15").findings;
    const dateRules = dateFindings.map((f) => `${f.path}:${f.rule}`);
    expect(dateRules).toContain("src/_shims/expired-date.ts:shim-retirement-due");
    expect(dateRules).toContain("src/_shims/bad-reason.ts:shim-invalid-reason");
    expect(dateRules).toContain("src/_shims/bad-reason.ts:shim-missing-remove-when");
    expect(dateRules).toContain("src/_shims/no-doc.ts:shim-missing-tag");
    expect(dateFindings.some((f) => f.path === "src/_shims/active-date.ts")).toBe(false);
    const dueOn = (todayIso: string): boolean =>
      scanWorkingTree(dateRepo, dateConfig, todayIso).findings.some(
        (f) => f.path === "src/_shims/active-date.ts" && f.rule === "shim-retirement-due",
      );
    expect(dueOn("2027-01-14")).toBe(false);
    expect(dueOn("2027-01-15")).toBe(true);

    const monoLock = [
      "lockfileVersion: '9.0'",
      "importers:",
      "  .:",
      "    dependencies:",
      "      shared-lib:",
      "        version: 1.0.0",
      "  packages/app:",
      "    dependencies:",
      "      shared-lib:",
      "        version: 2.5.0",
    ].join("\n");
    const monoRepo = makeTempRepo({
      "pnpm-lock.yaml": monoLock,
      "packages/app/src/_shims/old.ts": [
        "/**",
        " * SHIM(shared-lib): Upstream v1 parser drops empty fields.",
        " * Remove when: shared-lib >= 2.0.0",
        " */",
        "export const x = 1;",
      ].join("\n"),
    });
    const monoConfig = parseConfigText(
      '[ts]\nsource_roots = ["packages/app/src"]\nshim_paths = ["packages/app/src/_shims"]\n',
      { repoRoot: monoRepo },
    );
    const monoFindings = scanWorkingTree(monoRepo, monoConfig).findings;
    expect(monoFindings.some((f) => f.rule === "shim-retirement-due")).toBe(true);

    const missingLockRepo = makeTempRepo({
      "src/_shims/no-lock.ts": [
        "/**",
        " * SHIM(some-lib): Upstream v1 omits narrow overload for parse().",
        " * Remove when: some-lib >= 2.0.0",
        " */",
        "export const y = 1;",
      ].join("\n"),
    });
    const missingLockCfg = parseConfigText('[ts]\nshim_paths = ["src/_shims"]\n', {
      repoRoot: missingLockRepo,
    });
    expect(
      scanWorkingTree(missingLockRepo, missingLockCfg).findings.some(
        (f) => f.rule === "shim-unknown-package",
      ),
    ).toBe(true);

    const badLockRepo = makeTempRepo({
      "package-lock.json": "{not-json",
      "src/_shims/broken-lock.ts": [
        "/**",
        " * SHIM(some-lib): Upstream v1 omits narrow overload for parse().",
        " * Remove when: some-lib >= 2.0.0",
        " */",
        "export const y = 1;",
      ].join("\n"),
    });
    const badLockCfg = parseConfigText('[ts]\nshim_paths = ["src/_shims"]\n', {
      repoRoot: badLockRepo,
    });
    expect(
      scanWorkingTree(badLockRepo, badLockCfg).findings.some(
        (f) => f.rule === "shim-unknown-package",
      ),
    ).toBe(true);

    const bunLockRepo = makeTempRepo({
      "bun.lock": "{}",
      "src/_shims/bun-lock.ts": [
        "/**",
        " * SHIM(some-lib): Upstream v1 omits narrow overload for parse().",
        " * Remove when: some-lib >= 2.0.0",
        " */",
        "export const y = 1;",
      ].join("\n"),
    });
    const bunLockCfg = parseConfigText('[ts]\nshim_paths = ["src/_shims"]\n', {
      repoRoot: bunLockRepo,
    });
    expect(
      scanWorkingTree(bunLockRepo, bunLockCfg).findings.some(
        (f) => f.rule === "shim-unknown-package",
      ),
    ).toBe(true);

    const npmAliasLock = [
      "lockfileVersion: '9.0'",
      "importers:",
      "  .:",
      "    dependencies:",
      "      aliased:",
      "        version: npm:@real/pkg@2.0.0(react@19.3.1)",
    ].join("\n");
    const aliasRepo = makeTempRepo({
      "pnpm-lock.yaml": npmAliasLock,
      "src/_shims/alias-shim.ts": [
        "/**",
        " * SHIM(aliased): Upstream v1 parser drops empty fields.",
        " * Remove when: aliased >= 2.0.0",
        " */",
        "export const z = 1;",
      ].join("\n"),
    });
    const aliasCfg = parseConfigText('[ts]\nshim_paths = ["src/_shims"]\n', {
      repoRoot: aliasRepo,
    });
    expect(
      scanWorkingTree(aliasRepo, aliasCfg).findings.some((f) => f.rule === "shim-retirement-due"),
    ).toBe(true);

    const npmMissingPkg = makeTempRepo({
      "package-lock.json": JSON.stringify({ lockfileVersion: 3, packages: {} }),
      "src/_shims/missing.ts": [
        "/**",
        " * SHIM(absent-pkg): Upstream v1 parser drops empty fields.",
        " * Remove when: absent-pkg >= 2.0.0",
        " */",
        "export const m = 1;",
      ].join("\n"),
    });
    const npmMissingCfg = parseConfigText('[ts]\nshim_paths = ["src/_shims"]\n', {
      repoRoot: npmMissingPkg,
    });
    expect(
      scanWorkingTree(npmMissingPkg, npmMissingCfg).findings.some(
        (f) => f.rule === "shim-unknown-package",
      ),
    ).toBe(true);
  });

  it("catches test-skip/fails/each([])/source-scraping bypasses and production VITEST detection", () => {
    const repo = makeTempRepo({
      "src/app.ts": [
        "import { expect } from 'vitest';",
        "export const isTest = process.env.VITEST || process.env.NODE_ENV === 'test' || import.meta.vitest;",
        "export const keep = expect;",
      ].join("\n"),
      "tests/gaming.test.ts": [
        "import fs from 'node:fs';",
        "import { it as spec, test, vi } from 'vitest';",
        "spec.skip('skipped', () => {});",
        "xit('direct xit', () => {});",
        "fit('direct fit', () => {});",
        "test.only('focused', () => {});",
        "test.todo('todo');",
        "test.fails('inverted', () => {});",
        "test.skipIf(true)('conditional', () => {});",
        "test.each([])('empty', () => {});",
        "spec('opt', { fails: true }, () => {});",
        "spec('ctx', (ctx) => { ctx.skip(); });",
        "vi.stubEnv('VITEST', 'false');",
        "const scraped = fs.readFileSync('src/app.ts', 'utf8');",
        "const okTmp = fs.readFileSync(pathJoin(tmpDir, 'src/app.ts'), 'utf8');",
        "export const keep = [scraped, okTmp];",
      ].join("\n"),
    });

    const config = parseConfigText(null, { repoRoot: repo });
    const report = scanWorkingTree(repo, config);
    const prodFindings = report.findings.filter((f) => f.rule === "no-test-detection-in-src");
    const skipFindings = report.findings.filter((f) => f.rule === "no-unapproved-test-skip");
    const scrapeFindings = report.findings.filter((f) => f.rule === "no-source-scraping-tests");

    expect(prodFindings).toHaveLength(4);
    expect(skipFindings).toHaveLength(11);
    expect(scrapeFindings).toHaveLength(1);
    expect(scrapeFindings[0]?.line).toBe(14);
  });
});
