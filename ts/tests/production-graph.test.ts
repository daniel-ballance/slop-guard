import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, expect, it } from "vitest";
import { loadConfig, scanWorkingTree } from "../src/index.ts";
const dirs: string[] = [];
function scan(files: Record<string, string>) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "sg-edges-"));
  dirs.push(root);
  for (const [name, content] of Object.entries(files)) {
    const file = path.join(root, name);
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, content);
  }
  return scanWorkingTree(root, loadConfig(root)).findings;
}
afterEach(() => {
  for (const dir of dirs.splice(0)) fs.rmSync(dir, { recursive: true, force: true });
});

it("blocks every production route into a test or unscanned bridge and scans targets as production", () => {
  const findings = scan({
    "slop-guard.toml": '[ts]\nbootstrap_paths=["src"]',
    "package.json": JSON.stringify({
      name: "mono",
      imports: { "#hidden": "./src/b.test.ts" },
      exports: { "./b": { import: "./src/b.test.ts" } },
    }),
    "src/a.ts": [
      'export * from "./b.test.ts?live"',
      'import "./b.test.ts#fragment"',
      'import "./b%2etest.ts"',
      'import "#hidden"',
      'import "mono/b"',
      'const s="./b.test."+"ts";import(s)',
      'import "../bridge"',
      'import "./b.TEST.js"',
    ].join(";\n"),
    "bridge.ts": 'export * from "./tests/w.js";',
    "tests/w.ts": "export const w:any=1;",
    "src/b.test.ts": 'export const b:any=eval("42");',
  });
  expect(
    findings.filter(
      (f) => f.rule === "layer-boundary-violation" && f.path === "src/a.ts" && f.blocking,
    ),
  ).toHaveLength(8);
  expect(findings.filter((f) => f.rule === "no-any-outside-shims").map((f) => f.path)).toEqual([
    "src/b.test.ts",
    "tests/w.ts",
  ]);
  expect(findings.find((f) => f.path === "bridge.ts")?.blocking).toBe(true);
});
it("treats package entries, shipped JS and mapped workspace names as production", () => {
  const findings = scan({
    "package.json": JSON.stringify({
      workspaces: ["pkgs/*"],
      files: ["src/b.test.js"],
      bin: { tool: "./src/bin.spec.ts" },
    }),
    "slop-guard.toml":
      '[ts]\nsource_roots=["src","pkgs/lib"]\n[[ts.layer_rules]]\nname="api"\nfrom=["src"]\nforbid=["pkgs/lib"]',
    "pkgs/lib/package.json": JSON.stringify({ name: "@x/lib", exports: { "./*": "./*.ts" } }),
    "pkgs/lib/index.ts": "export {};",
    "pkgs/lib/hidden.test.ts": 'eval("x")',
    "src/a.ts": 'import "@x/lib/hidden.test";',
    "src/bin.spec.ts": "export const x:any=1;",
    "src/b.test.js": 'eval("x");',
  });
  for (const p of ["src/b.test.js", "src/bin.spec.ts", "pkgs/lib/hidden.test.ts"])
    expect(findings.some((f) => f.path === p)).toBe(true);
  expect(findings.find((f) => f.rule === "no-untyped-js-in-src")?.path).toBe("src/b.test.js");
  expect(
    findings.filter((f) => f.path === "src/a.ts" && f.rule === "layer-boundary-violation"),
  ).toHaveLength(2);
});
it("rejects ambiguous domain candidates, tsconfig aliases, index.mts and encoded shim detours", () => {
  const findings = scan({
    "slop-guard.toml":
      '[ts]\ndomain_paths=["src/a.ts","src/b/index.ts","src/c.ts"]\nallowed_js_paths=["src/c.js"]\nshim_paths=["src/_shims"]\n[[ts.layer_rules]]\nname="api"\nfrom=["src/a.ts"]\nforbid=["src/db/index.mts"]',
    "tsconfig.json": '{"compilerOptions":{"baseUrl":"src","paths":{"@data/*":["*"]}}}',
    "src/a.ts":
      'import "./b";import "./c.js";import "@data/db";import "db";import "./db/index.mts?q";',
    "src/b/index.ts": "export {};",
    "src/b.ts": "export const b=Date.now();",
    "src/c.ts": "export {};",
    "src/c.js": "export const c=Date.now();",
    "src/db/index.mts": "export {};",
    "src/_shims/index.ts": 'export * from "./%2e%2e/a.ts";',
  });
  expect(findings.filter((f) => f.rule === "domain-purity")).toHaveLength(5);
  expect(findings.filter((f) => f.rule === "layer-boundary-violation")).toHaveLength(3);
  expect(findings.map((f) => f.rule)).toContain("shim-index-exports-only");
});
it("checks ambient augmentation and expired shims independently of test naming", () => {
  const findings = scan({
    "slop-guard.toml": '[ts]\nshim_paths=["src/_shims"]',
    "src/a.ts": "export {};",
    "src/x.test.ts": "declare global {var data:any;} export {};",
    "src/_shims/old.test.ts":
      "/**\n * SHIM(dep): upstream declaration workaround for missing function.\n * Remove when: review-by: 2020-01-01\n */\nexport {};",
  });
  expect(findings.map((f) => f.rule)).toContain("no-ambient-escape-outside-shims");
  expect(findings.some((f) => f.path.endsWith("old.test.ts") && f.blocking)).toBe(true);
});
it("follows JSONC compiler inheritance for workspace and root aliases without following cycles", () => {
  const findings = scan({
    "tsconfig.json": '{"extends":"./config/base"}',
    "config/base.json":
      '{"extends":"../tsconfig.json","compilerOptions":{"baseUrl":"../src","paths":{"@alias/*":["*.test.ts"]},},}',
    "src/a.ts": 'import "@alias/internal";',
    "src/internal.test.ts": "export const secret:any=1;",
  });
  expect(findings.find((f) => f.rule === "layer-boundary-violation")?.blocking).toBe(true);
  expect(findings.map((f) => f.rule)).toContain("no-any-outside-shims");
});
it("reports each suppression once when a test module also receives production checks", () => {
  const findings = scan({
    "src/a.ts": 'export * from "./b.test.ts";',
    "src/b.test.ts": "// Stryker disable all\nexport const x=1;",
  });
  expect(findings.filter((f) => f.rule === "no-inline-suppression")).toHaveLength(1);
});

it("never grants builtins or external packages via paths or package names", () => {
  const hits = scan({
    "slop-guard.toml": '[ts]\ndomain_paths=["src"]',
    "src/a.ts": 'import "fs";import "child_process";import "impure";',
    "src/clean.ts": "export {};",
    "package.json": '{"name":"fs","exports":"./src/clean.ts","dependencies":{"impure":"1.0.0"}}',
    "tsconfig.json":
      '{"compilerOptions":{"paths":{"child_process":["./src/clean.ts"],"impure":["./src/clean.ts"]}}}',
  });
  expect(hits.filter((f) => f.rule === "domain-purity").map((f) => f.symbol)).toEqual([
    "fs",
    "child_process",
    "impure",
  ]);
});

it.each([
  'export * from "../../b/test/evil.ts";',
  'let p="../b.test.ts";export const load=()=>import(p);',
])("blocks unverifiable production edge %s", (code) => {
  const hits = scan({
    "slop-guard.toml": '[ts]\nbootstrap_paths=["src"]',
    "src/a.ts": code,
    "b.test.ts": "export {};",
  });
  expect(hits).toContainEqual(
    expect.objectContaining({ rule: "layer-boundary-violation", blocking: true }),
  );
});

it("applies files negations only to shipped files, preserving explicit entrypoints", () => {
  const hits = scan({
    "package.json": '{"files":["src","!src/**/*.test.ts"],"main":"./src/entry.test.ts"}',
    "src/a.ts": "export {};",
    "src/a.test.ts": 'import test from "node:test";',
    "src/entry.test.ts": "export {};",
    "src/dir/b.test.ts": "export {};",
    "src/c.spec.ts": "export {};",
  });
  expect(
    hits
      .filter((f) => f.rule === "layer-boundary-violation")
      .map((f) => f.symbol)
      .toSorted(),
  ).toEqual(["src/c.spec.ts", "src/entry.test.ts"]);
});

it.each(["package.json", "package.json?raw", "style.css", "icon.svg", "package.json/missing.ts"])(
  "ignores non-code import %s",
  (target) => {
    expect(
      scan({
        "package.json": '{"version":"1.0.0"}',
        "style.css": "body {}",
        "icon.svg": "<svg/>",
        "src/a.ts": `import "../${target}";`,
      }),
    ).toEqual([]);
  },
);

it.each(["fs", "node:fs", "child_process", "external/subpath"])(
  "checks conditional package imports of %s in every layer",
  (target) => {
    const hits = scan({
      "slop-guard.toml":
        '[ts]\ndomain_paths=["src"]\nreact=true\nui_paths=["src"]\nui_forbidden_imports=["node:","external"]',
      "package.json": JSON.stringify({
        imports: { "#*": { node: target, default: "./src/*.ts" } },
      }),
      "src/a.ts": 'import "#x";',
      "src/x.ts": "export {};",
    });
    expect(hits.map((f) => f.rule)).toEqual(["domain-purity", "layer-boundary-violation"]);
  },
);

it.each(["main", "bin", "exports", "files"])(
  "checks a tool config shipped via %s as production",
  (field) => {
    const hits = scan({
      "package.json": JSON.stringify({
        [field]: field === "files" ? ["*.config.ts"] : "./vitest.config.ts",
      }),
      "vitest.config.ts": 'export const evil: any = eval("42");',
      "src/a.ts": "export {};",
    });
    expect(hits.map((f) => f.rule)).toEqual([
      "layer-boundary-violation",
      "no-any-outside-shims",
      "no-dynamic-eval-outside-shims",
    ]);
  },
);
it("blocks package entries outside the target without reading them", () => {
  const hits = scan({ "package.json": '{"main":"../outside.ts"}', "src/a.ts": "export {};" });
  expect(hits).toContainEqual(
    expect.objectContaining({
      rule: "layer-boundary-violation",
      path: "package.json",
      symbol: "../outside.ts",
      blocking: true,
    }),
  );
});

it("does not substitute code siblings for existing data assets", () => {
  const hits = scan({
    "src/a.ts": 'import "../asset.json?raw";',
    "asset.json": "{}",
    "asset.json.ts": "export const value:any=0;",
  });
  expect(hits).toEqual([]);
});
