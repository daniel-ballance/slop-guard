import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { parseConfigText, scanWorkingTree } from "../src/index.ts";

const tempDirs: string[] = [];

function makeTempRepo(files: Readonly<Record<string, string>>): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "sg-ts-core-"));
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

describe("core comment, escape, structure, config, and purity checks", () => {
  it("allows declaration JSDoc and magic comments while catching body JSDoc, line comments, and JSDoc suppressions", () => {
    const repo = makeTempRepo({
      "src/app.ts": [
        "/**",
        " * Module doc.",
        " */",
        "/** Exported doc. */",
        "export const clean = /* @__PURE__ */ (() => 1)();",
        "export function bad(): number {",
        "  /** HACK: body excuse comment */",
        "  // line excuse",
        "  /* block excuse */",
        "  return 1;",
        "}",
        "/** @ts-ignore smuggled in declaration jsdoc */",
        "export const smuggled = 2;",
        "/***/",
        "export const pseudo = 3;",
        "/*** triple star */",
        "export const triple = 4;",
      ].join("\n"),
      "src/vite-env.d.ts": '/// <reference types="vite/client" />\n',
    });

    const config = parseConfigText(null, { repoRoot: repo });
    const report = scanWorkingTree(repo, config);
    const rules = report.findings.map((f) => `${f.path}:${String(f.line)}:${f.rule}`);

    expect(rules).toContain("src/app.ts:7:no-comments");
    expect(rules).toContain("src/app.ts:8:no-comments");
    expect(rules).toContain("src/app.ts:9:no-comments");
    expect(rules).toContain("src/app.ts:12:no-inline-suppression");
    expect(rules).toContain("src/app.ts:14:no-comments");
    expect(rules).toContain("src/app.ts:16:no-comments");
    expect(report.findings.some((f) => f.path === "src/vite-env.d.ts")).toBe(false);
    expect(report.findings.some((f) => f.line === 5)).toBe(false);
  });

  it("catches TypeScript escape hatches while permitting as const and satisfies", () => {
    const repo = makeTempRepo({
      "src/escapes.ts": [
        "import vm from 'node:vm';",
        "export const ok = { a: 1 } as const;",
        "export const sat = { a: 1 } satisfies Record<string, number>;",
        "export const badAny: Record<string, any> = {};",
        "export const badCast = (ok as unknown) as string;",
        "export const badNonNull = ok.a!;",
        "export let badDefinite!: string;",
        "export class Box { field!: number; }",
        "export const badEval = (0, eval)('1');",
        "export const badGlobalEval = globalThis['eval']('1');",
        "export const badFn = Function('return 1');",
        "export const badMut = Reflect.set(ok, 'a', 2);",
        "export const badDyn = () => import('./other.ts');",
        "declare global { interface Window { injected: number; } }",
        "export const keepVm = vm;",
      ].join("\n"),
      "src/untyped.js": "export const x = 1;\n",
      "src/ambient.d.ts": "declare module 'fake' { export const x: number; }\n",
    });

    const config = parseConfigText(null, { repoRoot: repo });
    const report = scanWorkingTree(repo, config);
    const rules = new Set(report.findings.map((f) => f.rule));

    expect(rules.has("no-any-outside-shims")).toBe(true);
    expect(rules.has("no-unsafe-cast-outside-shims")).toBe(true);
    expect(rules.has("no-non-null-assertion-outside-shims")).toBe(true);
    expect(rules.has("no-dynamic-eval-outside-shims")).toBe(true);
    expect(rules.has("no-global-mutation-outside-shims")).toBe(true);
    expect(rules.has("no-dynamic-import")).toBe(true);
    expect(rules.has("no-untyped-js-in-src")).toBe(true);
    expect(rules.has("no-ambient-escape-outside-shims")).toBe(true);
    expect(report.findings.some((f) => f.line === 2 || f.line === 3)).toBe(false);
  });

  it("enforces anti-monolith caps, junk-drawer bans, and duplicate-block detection", () => {
    const repeatedBlock = Array.from(
      { length: 10 },
      (_, idx) => `  const computedValue${String(idx)} = input * ${String(idx + 2)} + 100;`,
    ).join("\n");
    const deepFn = [
      "export function tooDeep(a: boolean, b: boolean, c: boolean, d: boolean, e: boolean): number {",
      "  if (a) { if (b) { if (c) { if (d) { if (e) { return 1; } } } } }",
      "  return 0;",
      "}",
    ].join("\n");
    const godClass = [
      "export class GodService {",
      ...Array.from(
        { length: 13 },
        (_, i) => `  public m${String(i)}(): number { return ${String(i)}; }`,
      ),
      "}",
    ].join("\n");

    const repo = makeTempRepo({
      "src/utils.ts": "export const x = 1;\n",
      "src/a.ts": `export function runA(input: number): number {\n${repeatedBlock}\n  return computedValue0;\n}\n${deepFn}\n${godClass}\n`,
      "src/b.ts": `export function runB(input: number): number {\n${repeatedBlock}\n  return computedValue0;\n}\n`,
    });

    const config = parseConfigText("[ts]\nmax_file_loc = 25\nmax_function_loc = 8\n", {
      repoRoot: repo,
    });
    const report = scanWorkingTree(repo, config);
    const rules = new Set(report.findings.map((f) => f.rule));

    expect(rules.has("no-junk-drawer-module")).toBe(true);
    expect(rules.has("max-file-loc")).toBe(true);
    expect(rules.has("max-function-loc")).toBe(true);
    expect(rules.has("max-nesting-depth")).toBe(true);
    expect(rules.has("max-class-methods")).toBe(true);
    expect(rules.has("no-duplicate-blocks")).toBe(true);
  });

  it("enforces pure domain imports + ambient globals and architectural layer boundaries", () => {
    const repo = makeTempRepo({
      "src/domain/order.ts": [
        "import fs from 'node:fs';",
        "import { z } from 'zod';",
        "export const schema = z.string();",
        "export function createOrder(nowIso: string) {",
        "  const badClock = new Date();",
        "  const badNow = Date.now();",
        "  const badRng = Math.random();",
        "  const badFetch = fetch;",
        "  return { nowIso, badClock, badNow, badRng, badFetch, fs };",
        "}",
        "export function pureWithShadow(fetch: () => string): string {",
        "  return fetch();",
        "}",
      ].join("\n"),
      "src/services/orders.ts": "import { repo } from '../db/repo.ts';\nexport const s = repo;\n",
      "src/db/repo.ts": "export const repo = 1;\n",
    });

    const config = parseConfigText(
      [
        "[ts]",
        'domain_paths = ["src/domain"]',
        'domain_allowed_imports = ["zod"]',
        "[[ts.layer_rules]]",
        'name = "services-no-db"',
        'from = ["src/services"]',
        'forbid = ["src/db"]',
      ].join("\n"),
      { repoRoot: repo },
    );
    const report = scanWorkingTree(repo, config);
    const domainSymbols = report.findings
      .filter((f) => f.rule === "domain-purity")
      .map((f) => f.symbol);

    expect(domainSymbols).toContain("node:fs");
    expect(domainSymbols).toContain("new Date()");
    expect(domainSymbols).toContain("Date.now");
    expect(domainSymbols).toContain("Math.random");
    expect(domainSymbols).toContain("fetch");
    expect(report.findings.some((f) => f.rule === "domain-purity" && f.line === 12)).toBe(false);
    expect(
      report.findings.some(
        (f) => f.rule === "layer-boundary-violation" && f.path === "src/services/orders.ts",
      ),
    ).toBe(true);
  });

  it("catches shadow configs, syntax errors, empty role paths, escaping symlinks, and tracked-gitignored files", () => {
    const outsideDir = fs.mkdtempSync(path.join(os.tmpdir(), "sg-ts-outside-"));
    tempDirs.push(outsideDir);
    fs.writeFileSync(path.join(outsideDir, "secret.ts"), "export const s = 1;\n", "utf8");

    const repo = makeTempRepo({
      ".gitignore": "src/ignored.ts\n",
      "src/valid.ts": "export const ok = 1;\n",
      "src/broken.ts": "export const x = (;\n",
      "src/ignored.ts": "export const hidden = 1;\n",
      "src/.oxlintrc.json": "{}\n",
      "src/tsconfig.json": "{}\n",
    });
    fs.symlinkSync(path.join(outsideDir, "secret.ts"), path.join(repo, "src/escape-link.ts"));

    execFileSync("git", ["init", "-q"], { cwd: repo });
    execFileSync("git", ["config", "user.email", "test@example.com"], { cwd: repo });
    execFileSync("git", ["config", "user.name", "Test"], { cwd: repo });
    execFileSync("git", ["add", "-f", "src/ignored.ts"], { cwd: repo });
    execFileSync("git", ["add", ".gitignore", "src/valid.ts"], { cwd: repo });

    const config = parseConfigText('[ts]\ndomain_paths = ["src/nonexistent-domain"]\n', {
      repoRoot: repo,
    });
    const report = scanWorkingTree(repo, config);
    const rules = new Set(report.findings.map((f) => f.rule));

    expect(rules.has("syntax-error")).toBe(true);
    expect(rules.has("no-shadow-tool-config")).toBe(true);
    expect(rules.has("tracked-gitignored-file")).toBe(true);
    expect(rules.has("escaping-symlink")).toBe(true);
    expect(rules.has("empty-role-path")).toBe(true);
  });

  it("blocks missing/empty source roots and optional fail_on_unsupported_extensions while honoring disabled_rules for non-blocking rules only", () => {
    const emptyRepo = makeTempRepo({
      "src/Only.svelte": "<p>hi</p>\n",
    });
    const strictUnsupported = parseConfigText("[ts]\nfail_on_unsupported_extensions = true\n", {
      repoRoot: emptyRepo,
    });
    const unsupportedReport = scanWorkingTree(emptyRepo, strictUnsupported);
    expect(unsupportedReport.findings.some((f) => f.rule === "unsupported-source-extension")).toBe(
      true,
    );

    const missingRootCfg = parseConfigText('[ts]\nsource_roots = ["does-not-exist"]\n', {
      repoRoot: emptyRepo,
    });
    expect(
      scanWorkingTree(emptyRepo, missingRootCfg).findings.some(
        (f) => f.rule === "missing-src-tree",
      ),
    ).toBe(true);

    const disableRepo = makeTempRepo({
      "src/a.ts": "// comment\nexport const x = 1;\n",
      "src/.oxlintrc.json": "{}\n",
    });
    const disableCfg = parseConfigText(
      '[ts]\ndisabled_rules = ["no-comments", "no-shadow-tool-config"]\n',
      { repoRoot: disableRepo },
    );
    const disableFindings = scanWorkingTree(disableRepo, disableCfg).findings;
    expect(disableFindings.some((f) => f.rule === "no-comments")).toBe(false);
    expect(disableFindings.some((f) => f.rule === "no-shadow-tool-config")).toBe(true);

    const extraEscapes = makeTempRepo({
      "src/domain/pure-shadow.ts": [
        "import { z } from 'zod';",
        "export const schema = z.string();",
        "export function withDestructured(deps: { fetch: () => string }, arr: readonly [() => string]) {",
        "  const { fetch } = deps;",
        "  const [process] = arr;",
        "  try { return fetch() + process(); } catch (console) { return String(console); }",
        "}",
      ].join("\n"),
      "src/more-escapes.ts": [
        "import { createRequire } from 'node:module';",
        "export const req = createRequire(import.meta.url);",
        "globalThis.custom = 1;",
        "Object.assign(globalThis, { leaked: true });",
        "export const good = 1;",
      ].join("\n"),
    });
    const extraCfg = parseConfigText('[ts]\ndomain_paths = ["src/domain"]\n', {
      repoRoot: extraEscapes,
    });
    const extraFindings = scanWorkingTree(extraEscapes, extraCfg).findings;
    expect(extraFindings.some((f) => f.rule === "domain-purity")).toBe(false);
    expect(extraFindings.filter((f) => f.rule === "no-global-mutation-outside-shims")).toHaveLength(
      2,
    );
    expect(extraFindings.some((f) => f.rule === "no-dynamic-eval-outside-shims")).toBe(true);
  });
});
