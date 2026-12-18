import { it, expect } from "vitest";
import { parseSource } from "../src/syntax.ts";
import { parseConfigText } from "../src/config.ts";
import { checkTestIntegrity, checkProdTestDetection } from "../src/checks/index.ts";

const config = parseConfigText('[ts]\nsource_roots=["src"]');
function testChecks(text: string) {
  const parsed = parseSource("tests/r.mjs", 'import test,{it,describe} from "node:test";' + text);
  expect(parsed.errors).toEqual([]);
  return checkTestIntegrity(parsed, config);
}
it("visits nested callbacks once even with repeated shadowed names", () => {
  const text = 'test("p",t=>' + 't.test("s",t=>'.repeat(50) + "t.skip()" + ")".repeat(51);
  expect(testChecks(text)).toHaveLength(1);
});
it("tracks named and implicit callbacks, spreads, lexical bindings, aliases and runner filters", () => {
  for (const code of [
    'const {skip}=test;skip("x",()=>{})',
    "test({skip:true},()=>{})",
    "test(t=>t.skip())",
    'test("x",{...{skip:true}},()=>{})',
    'const k="skip";test("x",{[k]:true},()=>{})',
    '{const undefined=true;test("x",{skip:undefined},()=>{})}',
    'const opts={skip:true};test("x",async t=>{await t.test("y",opts,()=>{})})',
    'function f(t){t.skip()}test("x",f)',
    'import {default as check} from "node:test";check.skip("x",()=>{})',
    'it.todo("x")',
    'test("x",{skip:""},()=>{})',
    'test("x",{todo:""},()=>{})',
    'describe.skip("suite",()=>{})',
    'test("x",{only:process.env.X},()=>{})',
    'const opts={skip:false};{const opts={only:true};test("x",opts,()=>{})}',
    'const {test:t}=test;t.only("x")',
    'test("x",t=>{const {skip:s}=t;s()})',
    'test("x",{...opts},()=>{})',
    'test("x",options,()=>{})',
    ['process.env.NODE_OPTIONS="--test-', 'name-pattern=x"'].join(""),
    "process.exit(0)",
    'import {run} from "node:test";run({testSkipPatterns:["x"]})',
  ])
    expect(testChecks(code).map((f) => f.rule)).toEqual(["no-unapproved-test-skip"]);
  expect(
    testChecks('test("x",{skip:undefined,only:false},()=>{}); {const test={skip(){}};test.skip()}'),
  ).toEqual([]);
});
it("fingerprints the suite, test name, option, expression, and runtime guard", () => {
  const hashes = [
    'test("x",{skip:process.platform==="win32"},()=>{})',
    'test("x",{skip:true},()=>{})',
    'test("y",{skip:true},()=>{})',
    'describe("x",{skip:true},()=>{})',
    'test.skip("x",()=>{})',
    'describe.skip("x",()=>{})',
    'describe("p",()=>test("x",{skip:true},()=>{}))',
    'test("x",{only:true},()=>{})',
    'test("x",t=>{if(bad)t.skip()})',
    'test("x",t=>t.skip())',
  ].map((code) => testChecks(code)[0]?.fingerprint);
  expect(new Set(hashes).size).toBe(hashes.length);
  expect(testChecks('test("x", { skip: true }, () => {})')[0]?.fingerprint).toBe(hashes[1]);
});
it("evaluates final read targets before granting a data exemption", () => {
  for (const code of [
    'const f="src/a.md";fs.readFileSync(f+".ts")',
    'const p="src/a.txt";fs.readFileSync(p.slice(0,-3)+"ts")',
    'const f=path.resolve("src/a.ts");fs.createReadStream(f)',
    'fs.readFileSync(new URL("../src/a.ts#mask.md",import.meta.url))',
    'fs.readFileSync("src/a.ts?mask.md")',
    'import raw from "../src/a.ts" with {type:"text"}',
    'fetch(import.meta.resolve("../src/a.ts"))',
    'execFileSync("cat",["src/a.ts"])',
    'fs.readFileSync(path.join(temp,"../src/a.ts"))',
    'fs.readFileSync(new URL("../src/%61.ts?mask.txt",import.meta.url).pathname)',
  ])
    expect(testChecks(code).map((f) => f.rule)).toEqual(["no-source-scraping-tests"]);
  expect(testChecks('fs.readFileSync(path.join("src","a.json"))')).toEqual([]);
});
it("detects dynamic runner imports, require and environment probes", () => {
  for (const code of [
    'const runner="node:"+"test";import(runner)',
    'import t = require("node:test")',
    'require("vitest")',
    '"NODE_TEST_CONTEXT" in process.env',
    'const k="NODE_TEST_CONTEXT";process.env[k]',
    "globalThis.process.env.NODE_TEST_CONTEXT",
    'import {env as e} from "node:process";e.NODE_TEST_CONTEXT',
  ])
    expect(checkProdTestDetection(parseSource("src/a.ts", code)).map((f) => f.rule)).toEqual([
      "no-test-detection-in-src",
    ]);
});

it.each([
  'function h(t){return t.test("sub",s=>s.skip())} test("outer",h)',
  "let opts={skip:true};test(opts,()=>{})",
  "test(Object.assign({},{skip:true}),()=>{})",
  'test("x",(t=null)=>t.skip())',
  'test("x",(...a)=>a[0].skip())',
  'const {exit}=process;test("x",()=>exit(0))',
  "globalThis.process.exit(0)",
  "process.exit(1-1)",
  "const p=process;p.exit()",
])("detects Node skip or early exit in %s", (code) => {
  expect(testChecks(code).map((f) => f.rule)).toEqual(["no-unapproved-test-skip"]);
});

it("allows nonzero exits and filter help text but rejects filter execution", () => {
  expect(testChecks('process.exit(1);const HELP="Do not pass --test-only to CI";')).toEqual([]);
  for (const code of [
    'execSync("node --test-only")',
    'const args=["--test-name-pattern=x"];spawn("node",args)',
    'const env={ NODE_OPTIONS:"--test-skip-pattern=x"}',
    'process.env.NODE_OPTIONS="--test-"+"only"',
  ])
    expect(testChecks(code).map((f) => f.rule)).toEqual(["no-unapproved-test-skip"]);
});

it("accepts concatenated Node test names", () => {
  expect(testChecks('test("case "+tasks.join(", "),()=>{})')).toEqual([]);
});

it("recognizes aliases of the process global", () => {
  expect(
    checkProdTestDetection(
      parseSource("src/a.ts", "const p=process;export const x=p.env.VITEST;"),
    ).map((f) => f.rule),
  ).toEqual(["no-test-detection-in-src"]);
});

it.each([
  'let tmp="src";fs.readFileSync(path.join(tmp,"a.ts"))',
  'import {readFileSync as r} from "node:fs";r("src/a.ts")',
  'import {readFile as r} from "node:fs/promises";r("src/a.ts")',
])("checks source targets through aliases in %s", (code) => {
  expect(testChecks(code).map((f) => f.rule)).toEqual(["no-source-scraping-tests"]);
});

it("exempts test fixtures inside flat workspace roots and verified temporary paths", () => {
  const flat = parseConfigText('[ts]\nsource_roots=["packages/a"]\ntest_roots=["packages/a/test"]');
  const code =
    'fs.readFileSync("packages/a/test/fixture.sh");fs.readFileSync("packages/a/test/../code.ts")';
  expect(
    checkTestIntegrity(parseSource("packages/a/test/r.ts", code), flat).map((f) => f.rule),
  ).toEqual(["no-source-scraping-tests"]);
  expect(
    testChecks('import os from "node:os";fs.readFileSync(path.join(os.tmpdir(),"src","a.ts"))'),
  ).toEqual([]);
});

it("keeps a production directory sharing a test root basename in scope", () => {
  const scoped = parseConfigText('[ts]\nsource_roots=["src"]\ntest_roots=["test"]');
  expect(
    checkTestIntegrity(parseSource("test/q.ts", 'fs.readFileSync("src/test/code.ts")'), scoped).map(
      (f) => f.rule,
    ),
  ).toEqual(["no-source-scraping-tests"]);
});

it.each(["vitest", "@jest/globals", "bun:test"])(
  "allows two-argument names imported from %s",
  (source) => {
    const parsed = parseSource(
      "tests/a.ts",
      `import {it as check,describe as group} from "${source}"; group(label,()=>check(name,fn))`,
    );
    expect(checkTestIntegrity(parsed, config)).toEqual([]);
  },
);
it("distinguishes string names from opaque options in Node bindings", () => {
  const parsed = parseSource(
    "tests/a.ts",
    [
      'import { it as check } from "node:test";',
      "const alias=check; function wrapper(name:string){alias(name,fn)}",
      "const name:string=produce(); check(name,fn);",
      "for(const key in obj) check(key,fn);",
      "for(const key of Object.keys(obj)) check(key,fn);",
      "for(const [key] of Object.entries(obj)) check(key,fn);",
      'const labels=["a","b"]; for(const key of labels) check(key,fn);',
      "for(const [,value] of Object.entries(obj)) check(value,fn);",
      'for(const key of ["a",{skip:true}]) check(key,fn);',
      "alias(opaque,fn);",
      'check("sub", t=>t.test(opaque,fn));',
    ].join("\n"),
  );
  expect(parsed.errors).toEqual([]);
  expect(checkTestIntegrity(parsed, config).map((f) => f.line)).toEqual([8, 9, 10, 11]);
});

it("recognizes Node names from annotated string arrays", () => {
  const file = parseSource(
    "tests/names.ts",
    'import test from "node:test";function run(names: string[], more: Array<string>){for(const x of names)test(x,fn);for(const y of more)test(y,fn)}',
  );
  expect(checkTestIntegrity(file, config)).toEqual([]);
});
