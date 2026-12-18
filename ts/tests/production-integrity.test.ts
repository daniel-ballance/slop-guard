import { expect, it } from "vitest";
import { parseConfigText } from "../src/config.ts";
import { parseSource } from "../src/syntax.ts";
import { checkEscapes, checkComments } from "../src/checks/index.ts";
const config = parseConfigText("[ts]");
function rules(text: string) {
  const parsed = parseSource("src/a.ts", text);
  expect(parsed.errors).toEqual([]);
  return [...checkEscapes(parsed, config), ...checkComments(parsed, config)].map((f) => f.rule);
}
it("limits brands to type-only module locals and requires same-scope implementations", () => {
  for (const code of [
    "declare const process:unique symbol;export type X=typeof process;",
    "declare const tag:unique symbol;export const x=String(tag);",
    "declare const tag:unique symbol; type X=typeof tag;",
    "declare const tag:unique symbol;export {tag};",
    "export declare const tag:unique symbol;",
    "export function f(x:number):string;",
    "export function f(x:number):string; {function f(){}}",
    "declare enum E{X}",
  ])
    expect(rules(code)).toContain("no-ambient-escape-outside-shims");
  expect(rules("declare const tag:unique symbol;export type X={readonly [tag]:true};")).toEqual([]);
});
it("permits only resolution through a verified nonescaping node:module loader", () => {
  const prefix = 'import {createRequire as make} from "node:module";';
  const loader = "const req=make(import.meta.url);";
  expect(
    rules(prefix + 'make(import.meta.url).resolve("x");' + loader + 'req.resolve("x");'),
  ).toEqual([]);
  for (const code of [
    'req("x")',
    "export {req}",
    "const copy=req",
    "f(req)",
    "function f(){return req}",
    "req.resolve",
  ]) {
    expect(rules(prefix + loader + 'req.resolve("x");' + code)).toContain(
      "no-dynamic-eval-outside-shims",
    );
  }
  expect(rules(prefix + "export " + loader + 'req.resolve("x")')).toContain(
    "no-dynamic-eval-outside-shims",
  );
  expect(rules('createRequire("x").resolve("x")')).toContain("no-dynamic-eval-outside-shims");
});
it("accepts attached constructor property JSDoc only", () => {
  expect(rules("class C{constructor(/** member */ private readonly x:string){}}")).toEqual([]);
  expect(rules("class C{constructor(/** ordinary */ x:string){}}")).toContain("no-comments");
  expect(rules("class C{constructor(/** @ts-ignore */ private x:string){}}")).toContain(
    "no-inline-suppression",
  );
});
