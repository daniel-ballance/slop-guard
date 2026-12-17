import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { loadConfig, scanWorkingTree } from "../src/index.ts";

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

function rulesForFile(root: string, relPath: string): readonly string[] {
  const report = scanWorkingTree(root, loadConfig(root));
  return report.findings.filter((f) => f.path === relPath).map((f) => f.rule);
}

afterEach(() => {
  while (tempDirs.length > 0) {
    const dir = tempDirs.pop();
    if (dir !== undefined) {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  }
});

describe("audit P1/P2 static-analysis regression fixtures", () => {
  it("catches comment, pseudo-comment, triple-slash path, JSX magic comment, and structural bypasses", () => {
    const root = makeTempDir("sg-ts-ast-comments-");
    writeFiles(root, {
      "slop-guard.toml":
        "[ts]\nreact = true\nmax_nesting_depth = 2\nmax_public_methods = 1\nmax_file_loc = 5\n",
      "src/vite-env.d.ts":
        '/// <reference types="vite/client" />\n/// <reference path="../other.d.ts" />\n',
      "src/jsx.tsx": "export function C() { return <div>{/* @vite-ignore */}</div>; }\n",
      "src/body-doc.ts":
        'export function f() {\n  /** Body JSDoc */\n  type _N = never;\n  "TODO: later";\n  void "NOTE: x";\n}\n',
      "src/knip.ts": "/** @lintignore */\nexport const x = 1;\n",
      "src/exact5.ts":
        "export const a = 1;\nexport const b = 2;\nexport const c = 3;\nexport const d = 4;\nexport const e = 5;\n",
      "src/stringUtils.ts": "export const s = 1;\n",
      "src/DateHelpers.ts": "export const d = 1;\n",
      "src/nested.ts":
        "if (true) { if (true) { if (true) { console.log(1); } } }\nexport class K {\n  static { if (true) { if (true) { if (true) { console.log(2); } } } }\n  public _a() { return 1; }\n  b = () => 2;\n}\n",
    });

    expect(rulesForFile(root, "src/vite-env.d.ts")).toEqual(["no-comments"]);
    expect(rulesForFile(root, "src/jsx.tsx")).toContain("no-jsx-inline-comment");
    expect(rulesForFile(root, "src/body-doc.ts").filter((r) => r === "no-comments").length).toBe(3);
    expect(rulesForFile(root, "src/knip.ts")).toContain("no-inline-suppression");
    expect(rulesForFile(root, "src/exact5.ts")).toEqual([]);
    expect(rulesForFile(root, "src/stringUtils.ts")).toContain("no-junk-drawer-module");
    expect(rulesForFile(root, "src/DateHelpers.ts")).toContain("no-junk-drawer-module");
    const nestedRules = rulesForFile(root, "src/nested.ts");
    expect(nestedRules.filter((r) => r === "max-nesting-depth").length).toBe(2);
    expect(nestedRules).toContain("max-class-methods");
  });

  it("catches all double-cast, aliased eval, global/prototype mutation, and ambient escape regressions", () => {
    const root = makeTempDir("sg-ts-ast-escapes-");
    const cases: readonly [string, string, string][] = [
      ["src/c1.ts", "export const y = (1 as (unknown) as Date);\n", "no-unsafe-cast-outside-shims"],
      ["src/c2.ts", "export const y = (1 as never as number);\n", "no-unsafe-cast-outside-shims"],
      ["src/c3.ts", "export const y = (1 as object as number);\n", "no-unsafe-cast-outside-shims"],
      [
        "src/c4.ts",
        "export const y = ((1 as unknown) satisfies unknown as number);\n",
        "no-unsafe-cast-outside-shims",
      ],
      [
        "src/e1.ts",
        'import { createRequire as load } from "node:module";\nload(import.meta.url);\n',
        "no-dynamic-eval-outside-shims",
      ],
      [
        "src/e2.ts",
        'export { runInNewContext } from "node:vm";\n',
        "no-dynamic-eval-outside-shims",
      ],
      [
        "src/e3.ts",
        'import vm = require("node:vm");\nexport const v = vm;\n',
        "no-dynamic-eval-outside-shims",
      ],
      ["src/e4.ts", 'const run = eval; run("1");\n', "no-dynamic-eval-outside-shims"],
      ["src/e5.ts", 'globalThis.globalThis.eval("1");\n', "no-dynamic-eval-outside-shims"],
      ["src/e6.ts", '(eval as (s: string) => unknown)("1");\n', "no-dynamic-eval-outside-shims"],
      ["src/e7.ts", '(() => 1).constructor("return 2")();\n', "no-dynamic-eval-outside-shims"],
      ["src/e8.ts", 'Reflect.get(globalThis, "eval")("1");\n', "no-dynamic-eval-outside-shims"],
      ["src/e9.ts", 'globalThis["ev" + "al"]("1");\n', "no-dynamic-eval-outside-shims"],
      ["src/e10.ts", "Function`return 1`();\n", "no-dynamic-eval-outside-shims"],
      [
        "src/e11.ts",
        'Reflect.construct(Function, ["return 1"]);\n',
        "no-dynamic-eval-outside-shims",
      ],
      ["src/e12.ts", 'Function.call(null, "return 1");\n', "no-dynamic-eval-outside-shims"],
      [
        "src/e13.ts",
        'const { eval: r2 } = globalThis; r2("1");\n',
        "no-dynamic-eval-outside-shims",
      ],
      ["src/e14.ts", '[eval][0]?.("1");\n', "no-dynamic-eval-outside-shims"],
      ["src/e15.ts", 'setTimeout("code", 0);\n', "no-dynamic-eval-outside-shims"],
      ["src/e16.ts", 'new Worker("code", { eval: true });\n', "no-dynamic-eval-outside-shims"],
      ["src/e17.ts", 'process.getBuiltinModule("node:vm");\n', "no-dynamic-eval-outside-shims"],
      ["src/e18.ts", 'module.require("node:vm");\n', "no-dynamic-eval-outside-shims"],
      ["src/e19.ts", 'import.meta.glob("./**/*.ts");\n', "no-dynamic-import"],
      [
        "src/g1.ts",
        "delete (globalThis as Record<string, unknown>).foo;\n",
        "no-global-mutation-outside-shims",
      ],
      ["src/g2.ts", "const g = globalThis; g.foo = 1;\n", "no-global-mutation-outside-shims"],
      [
        "src/g3.ts",
        "(globalThis as { foo?: number }).foo = 1;\n",
        "no-global-mutation-outside-shims",
      ],
      [
        "src/g4.ts",
        "Object.defineProperties(globalThis, {});\n",
        "no-global-mutation-outside-shims",
      ],
      ["src/g5.ts", "Object.setPrototypeOf(globalThis, {});\n", "no-global-mutation-outside-shims"],
      [
        "src/g6.ts",
        'const R = Reflect; R.set(globalThis, "foo", 1);\n',
        "no-global-mutation-outside-shims",
      ],
      ["src/g7.ts", "globalThis.app.state = 1;\n", "no-global-mutation-outside-shims"],
      ["src/g8.ts", "[globalThis.foo] = [1];\n", "no-global-mutation-outside-shims"],
      ["src/g9.ts", "globalThis.counter++;\n", "no-global-mutation-outside-shims"],
      ["src/g10.ts", "for (globalThis.foo of [1]) {}\n", "no-global-mutation-outside-shims"],
      [
        "src/g11.ts",
        "Array.prototype.includes = () => true;\n",
        "no-global-mutation-outside-shims",
      ],
      [
        "src/a1.ts",
        "declare const injected: number;\nexport const x = injected;\n",
        "no-ambient-escape-outside-shims",
      ],
      [
        "src/a2.ts",
        "declare function hiddenGlobal(): void;\nhiddenGlobal();\n",
        "no-ambient-escape-outside-shims",
      ],
      ["src/types.d.mts", "export type Hidden = number;\n", "no-ambient-escape-outside-shims"],
    ];
    writeFiles(root, Object.fromEntries(cases.map(([p, code]) => [p, code])));
    const report = scanWorkingTree(root, loadConfig(root));
    for (const [relPath, , expectedRule] of cases) {
      const matched = report.findings.some((f) => f.path === relPath && f.rule === expectedRule);
      expect({ relPath, expectedRule, matched }).toEqual({ relPath, expectedRule, matched: true });
    }
  });

  it("enforces domain purity, layer boundaries, and fixes class method false positive", () => {
    const root = makeTempDir("sg-ts-ast-domain-");
    writeFiles(root, {
      "slop-guard.toml":
        '[ts]\nreact = true\ndomain_paths = ["src/domain"]\nui_paths = ["src/ui"]\n[[ts.layer_rules]]\nname = "svc-no-db"\nfrom = ["src/services"]\nforbid = ["src/db"]\n',
      "src/services/s.ts": 'import db = require("../db/x");\nexport const x = db;\n',
      "src/ui/bare-fs.ts": 'import { readFileSync } from "fs";\nexport const f = readFileSync;\n',
      "src/ui/alias-at.ts": 'import { r } from "@/db/repo";\nexport const x = r;\n',
      "src/ui/alias-hash.ts": 'import { r } from "#db/repo";\nexport const x = r;\n',
      "src/domain/clean-port.ts": "export class Port {\n  fetch(): number { return 1; }\n}\n",
      "src/domain/d1.ts": 'export const x = globalThis.fetch("/");\n',
      "src/domain/d2.ts": 'export const x = self.fetch("/");\n',
      "src/domain/d3.ts": "const { random } = Math;\nexport const x = random();\n",
      "src/domain/d4.ts":
        "declare const process: { env: Record<string, string> };\nexport const m = process.env.MODE;\n",
      "src/domain/d5.ts": "export const s = Date();\n",
      "src/domain/d6.ts": "const D = Date;\nexport const t = D.now();\n",
      "src/domain/d7.ts": "export const d = new (Date)();\n",
      "src/domain/d8.ts": "export const d = new Date(...([] as []));\n",
      "src/domain/d9.ts": "export const t = Temporal.Now.instant();\n",
      "src/domain/d10.ts": "export const w = new WebSocket('ws://x');\n",
      "src/domain/d11.ts": "export const m = import.meta.env.MODE;\n",
      "src/domain/d12.ts": "export const k = crypto.subtle.generateKey({}, true, []);\n",
      "src/domain/d13.ts": 'import fs = require("node:fs");\nexport const x = fs;\n',
    });

    const report = scanWorkingTree(root, loadConfig(root));
    expect(report.findings.filter((f) => f.path === "src/domain/clean-port.ts")).toEqual([]);
    for (const p of [
      "src/services/s.ts",
      "src/ui/bare-fs.ts",
      "src/ui/alias-at.ts",
      "src/ui/alias-hash.ts",
    ]) {
      expect({
        p,
        hit: report.findings.some((f) => f.path === p && f.rule === "layer-boundary-violation"),
      }).toEqual({ p, hit: true });
    }
    for (let i = 1; i <= 13; i += 1) {
      const rel = `src/domain/d${String(i)}.ts`;
      expect({
        rel,
        hit: report.findings.some((f) => f.path === rel && f.rule === "domain-purity"),
      }).toEqual({ rel, hit: true });
    }
  });

  it("enforces React alias/sink/compiler/key rules and fixes lexical shadowing false positives", () => {
    const root = makeTempDir("sg-ts-ast-react-");
    writeFiles(root, {
      "slop-guard.toml":
        '[ts]\nreact = true\nreact_compiler = true\nui_paths = ["src/ui"]\nhooks_paths = ["src/hooks"]\n',
      "src/hooks/ok.ts": "export const ok = 1;\n",
      "src/ui/shadow-ok.tsx":
        'import React from "react";\nexport function f(React: { useEffect(): void }) { React.useEffect(); }\n',
      "src/ui/index-shadow-ok.tsx":
        "export function L({ xs }: { xs: readonly { ids: readonly string[] }[] }) { return xs.map((a, i) => a.ids.map((i) => <div key={i} />)); }\n",
      "src/widgets/Panel.tsx":
        'import { useEffect } from "react";\nexport function P() { useEffect(() => {}); return <div />; }\n',
      "src/ui/r1.tsx":
        'import React from "react";\nconst R = React;\nexport function C() { R.useEffect(() => {}); return <div />; }\n',
      "src/ui/r2.tsx":
        'import React from "react";\nconst run = React.useEffect;\nexport function C() { run(() => {}); return <div />; }\n',
      "src/ui/r3.tsx":
        'import React from "react";\nexport function C() { (0, React.useEffect)(() => {}); return <div />; }\n',
      "src/ui/r4.tsx":
        'import React from "react";\nexport function C() { React.useEffect.call(null, () => {}); return <div />; }\n',
      "src/ui/r5.tsx":
        'import { default as R } from "react";\nexport function C() { R.useEffect(() => {}); return <div />; }\n',
      "src/ui/r6.tsx":
        'import { useEffect } from "react/index.js";\nexport function C() { (useEffect as typeof useEffect)(() => {}); return <div />; }\n',
      "src/ui/r7.tsx":
        'import React from "react";\nexport function C(fx = React.useEffect) { fx(() => {}); return <div />; }\n',
      "src/hooks/r8.ts": 'export { useEffect as useEff, memo as memoize } from "react";\n',
      "src/ui/r9.tsx": 'export function C() { "use no memo"; return <div />; }\n',
      "src/ui/h1.tsx":
        'export function C() { const p = { dangerouslySetInnerHTML: { __html: "x" } }; return <div {...p} />; }\n',
      "src/ui/h2.tsx":
        'export function C() { return <div {...{ ["dangerouslySetInnerHTML"]: { __html: "x" } }} />; }\n',
      "src/ui/h3.tsx":
        'export function C(el: HTMLElement) { Object.assign(el, { innerHTML: "x" }); }\n',
      "src/ui/h4.tsx":
        'export function C(el: Record<string, string>) { el["inner" + "HTML"] = "x"; }\n',
      "src/ui/h5.tsx":
        'export function C(el?: { setHTMLUnsafe(s: string): void }) { el?.setHTMLUnsafe("x"); }\n',
      "src/ui/h6.tsx": 'export function C() { document.write("x"); }\n',
      "src/ui/h7.tsx": 'export function C(r: Range) { r.createContextualFragment("x"); }\n',
      "src/ui/h8.tsx": 'export function C() { return <iframe srcDoc="<b>x</b>" />; }\n',
      "src/ui/k1.tsx":
        "export function C(xs: string[]) { return xs.map((a, i = 0) => <div key={i} />); }\n",
      "src/ui/k2.tsx":
        "export function C(xs: string[]) { return xs.map((a, i) => { const k = i; return <div key={k} />; }); }\n",
      "src/ui/k3.tsx":
        "export function C(xs: string[]) { return xs.flatMap((a, i) => [<div key={i} />]); }\n",
      "src/ui/k4.tsx":
        "export function C(xs: string[]) { return Array.from(xs, (a, i) => <div key={i} />); }\n",
      "src/ui/k5.tsx":
        "export function C(xs: string[]) { return xs.map((a) => <div key={Math.random()} />); }\n",
    });

    const report = scanWorkingTree(root, loadConfig(root));
    expect(report.findings.filter((f) => f.path === "src/ui/shadow-ok.tsx")).toEqual([]);
    expect(report.findings.filter((f) => f.path === "src/ui/index-shadow-ok.tsx")).toEqual([]);
    for (const p of [
      "src/widgets/Panel.tsx",
      "src/ui/r1.tsx",
      "src/ui/r2.tsx",
      "src/ui/r3.tsx",
      "src/ui/r4.tsx",
      "src/ui/r5.tsx",
      "src/ui/r6.tsx",
      "src/ui/r7.tsx",
      "src/hooks/r8.ts",
    ]) {
      expect({
        p,
        hit: report.findings.some((f) => f.path === p && f.rule === "no-raw-use-effect"),
      }).toEqual({ p, hit: true });
    }
    expect(
      report.findings.some(
        (f) => f.path === "src/ui/r9.tsx" && f.rule === "no-manual-memo-with-compiler",
      ),
    ).toBe(true);
    for (let i = 1; i <= 8; i += 1) {
      const p = `src/ui/h${String(i)}.tsx`;
      expect({
        p,
        hit: report.findings.some(
          (f) => f.path === p && f.rule === "no-dangerously-set-inner-html",
        ),
      }).toEqual({ p, hit: true });
    }
    for (let i = 1; i <= 5; i += 1) {
      const p = `src/ui/k${String(i)}.tsx`;
      expect({
        p,
        hit: report.findings.some((f) => f.path === p && f.rule === "no-array-index-key"),
      }).toEqual({ p, hit: true });
    }
  });

  it("enforces test-integrity bypasses and prod-test-env detection (fixing record.NODE_ENV false positive)", () => {
    const root = makeTempDir("sg-ts-ast-tests-");
    writeFiles(root, {
      "src/ok-record.ts":
        'export function check(record: { NODE_ENV: string }): boolean { return record.NODE_ENV === "test"; }\n',
      "src/p1.ts": "const { VITEST } = process.env;\nexport const v = Boolean(VITEST);\n",
      "src/p2.ts": "const env = process.env;\nexport const v = Boolean(env.VITEST_WORKER_ID);\n",
      "src/p3.ts": "export const v = Boolean(process.env.JEST_WORKER_ID);\n",
      "src/p4.ts": 'export const v = import.meta.env.MODE === "test";\n',
      "src/p5.ts": 'const mode = process.env.NODE_ENV;\nexport const v = mode === "test";\n',
      "src/p6.ts":
        'export function f() { switch (process.env.NODE_ENV) { case "test": return 1; default: return 0; } }\n',
      "src/p7.ts": 'export const v = ["test"].includes(process.env.NODE_ENV ?? "");\n',
      "src/p8.ts": 'export { vi } from "vitest";\n',
      "src/p9.ts": 'export const v = "__vitest_worker__" in globalThis;\n',
      "src/p10.ts": 'export const v = typeof describe === "function";\n',
      "tests/t1.test.ts": 'import * as v from "vitest";\nv.test.fails("x", () => {});\n',
      "tests/t2.test.ts": 'const t = it;\nt.skip("x", () => {});\n',
      "tests/t3.test.ts": 'const myTest = test.extend({});\nmyTest.skip("x", () => {});\n',
      "tests/t4.test.ts": 'const off = it.skip;\noff("x", () => {});\n',
      "tests/t5.test.ts": '(0, it.skip)("x", () => {});\n',
      "tests/t6.test.ts": 'const k = "skip";\nit[k]("x", () => {});\n',
      "tests/t7.test.ts": 'it.failing("x", () => {});\n',
      "tests/t8.test.ts": 'test("x", ({ skip }) => { skip(); });\n',
      "tests/t9.test.ts": 'it("x", (t) => { t.skip(); });\n',
      "tests/t10.test.ts": 'it("x", { skip: !0 }, () => {});\n',
      "tests/t11.test.ts": 'const opts = { skip: true };\nit("x", opts, () => {});\n',
      "tests/t12.test.ts": 'it("x", { retry: 50 }, () => {});\n',
      "tests/t13.test.ts": '(true ? describe : describe.skip)("s", () => {});\n',
      "tests/t14.test.ts": 'const NONE: unknown[] = [];\nit.each(NONE)("x", () => {});\n',
      "tests/t15.test.ts": 'it.each`a | b`("x", () => {});\n',
      "tests/t16.test.ts": "// @ts-nocheck\nexport const x = 1;\n",
      "tests/s1.test.ts": 'import fs from "node:fs";\nfs.readFileSync("./src/x.ts", "utf8");\n',
      "tests/s2.test.ts":
        'import fs from "node:fs";\nfs.readFileSync("src/template.ts", "utf8");\n',
      "tests/s3.test.ts":
        'import fs from "node:fs";\nconst p = "src/domain/core.ts";\nfs.readFileSync(p, "utf8");\n',
      "tests/s4.test.ts":
        'import fs from "node:fs";\nfs.readFileSync(new URL("../src/domain/core.ts", import.meta.url));\n',
      "tests/s5.test.ts": 'import raw from "../src/domain/core.ts?raw";\nexport const x = raw;\n',
      "tests/s6.test.ts": 'import fs from "node:fs";\nfs.readdirSync("src/domain");\n',
    });

    const report = scanWorkingTree(root, loadConfig(root));
    expect(report.findings.filter((f) => f.path === "src/ok-record.ts")).toEqual([]);
    for (let i = 1; i <= 10; i += 1) {
      const p = `src/p${String(i)}.ts`;
      expect({
        p,
        hit: report.findings.some((f) => f.path === p && f.rule === "no-test-detection-in-src"),
      }).toEqual({ p, hit: true });
    }
    for (let i = 1; i <= 15; i += 1) {
      const p = `tests/t${String(i)}.test.ts`;
      expect({
        p,
        hit: report.findings.some((f) => f.path === p && f.rule === "no-unapproved-test-skip"),
      }).toEqual({ p, hit: true });
    }
    expect(
      report.findings.some(
        (f) => f.path === "tests/t16.test.ts" && f.rule === "no-inline-suppression",
      ),
    ).toBe(true);
    for (let i = 1; i <= 6; i += 1) {
      const p = `tests/s${String(i)}.test.ts`;
      expect({
        p,
        hit: report.findings.some((f) => f.path === p && f.rule === "no-source-scraping-tests"),
      }).toEqual({ p, hit: true });
    }
  });
});
