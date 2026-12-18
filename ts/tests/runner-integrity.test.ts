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
