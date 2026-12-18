import {
  getNodeArrayProp,
  getNodeProp,
  staticStringValue,
  staticMemberName,
  unwrapExpr,
  type AstNode,
} from "../syntax.ts";
import { nameOf, type Bindings } from "./bindings.ts";

const RUNNERS = new Set([
  "test",
  "it",
  "describe",
  "suite",
  "xit",
  "xtest",
  "xdescribe",
  "fit",
  "fdescribe",
]);
const METHODS = new Set([
  "skip",
  "only",
  "todo",
  "fails",
  "failing",
  "skipIf",
  "runIf",
  "each",
  "for",
]);
const OPTIONS = new Set([
  "skip",
  "only",
  "todo",
  "fails",
  "testNamePatterns",
  "testSkipPatterns",
  "onlyTests",
]);
const CALLBACKS = new Set(["FunctionDeclaration", "FunctionExpression", "ArrowFunctionExpression"]);

function keyOf(node: AstNode, key: string, b: Bindings) {
  const prop = getNodeProp(node, key);
  return node["computed"] ? b.string(prop) : nameOf(prop);
}

function importRoot(spec: AstNode, b: Bindings): string | null {
  const parent = b.parent.get(spec);
  if (!parent) return null;
  const source = staticStringValue(getNodeProp(parent, "source"));
  if (source !== "node:test" && source !== "vitest") return null;
  const name = nameOf(getNodeProp(spec, "imported"));
  if (spec.type === "ImportNamespaceSpecifier") return "namespace";
  if (spec.type === "ImportDefaultSpecifier" || name === "default") return "test";
  return name;
}

function modifier(parts: readonly string[]): string | null {
  const [first, second] = parts;
  if (!first) return null;
  if (first === "run") return first;
  return chainModifier(first, second ?? "", parts);
}
function chainModifier(first: string, second: string, parts: readonly string[]) {
  if (first === "vi" && second === "stubEnv") return second;
  if (first === "namespace" && !RUNNERS.has(second)) return null;
  if (first === "ctx" && second !== "test")
    return ["skip", "todo"].includes(second) ? second : null;
  if (!RUNNERS.has(first) && !["namespace", "ctx"].includes(first)) return null;
  if (/^(?:x|f)/.test(first)) return first;
  return parts.find((p) => METHODS.has(p)) ?? "runner";
}

function contextParam(fn: AstNode) {
  const param = getNodeArrayProp(fn, "params")[0];
  if (param?.type === "AssignmentPattern") return getNodeProp(param, "left");
  if (param?.type === "RestElement") return getNodeProp(param, "argument");
  return param;
}

export class RunnerBindings {
  readonly contexts = new Set<AstNode>();
  readonly nodeRunners = new Set<AstNode>();
  readonly nodeContexts = new Set<AstNode>();
  readonly identities = new Map<AstNode, string[]>();
  readonly bindings: Bindings;
  constructor(b: Bindings) {
    this.bindings = b;
  }

  private context(id: AstNode, parts: string[]) {
    if (this.bindings.parent.get(id)?.type === "RestElement" && parts.shift() !== "0") return null;
    return "ctx";
  }

  private identifier(node: AstNode, parts: string[]): AstNode | string | null {
    const b = this.bindings;
    const id = b.binding(node);
    if (!id) return nameOf(node);
    if (this.contexts.has(id)) return this.context(id, parts);
    const parent = b.parent.get(id);
    if (!parent) return null;
    if (parent.type.startsWith("Import")) return importRoot(parent, b);
    if (parent.type === "Property") {
      parts.unshift(keyOf(parent, "key", b) ?? "");
      const pattern = b.parent.get(parent);
      if (!pattern) return null;
      if (this.contexts.has(pattern)) return "ctx";
      const declaration = b.parent.get(pattern);
      return declaration ? getNodeProp(declaration, "init") : null;
    }
    return parent.type === "VariableDeclarator" ? getNodeProp(parent, "init") : null;
  }

  private step(node: AstNode, parts: string[]): AstNode | string | null {
    if (node.type === "Identifier") return this.identifier(node, parts);
    if (node.type === "MemberExpression") {
      const prop = getNodeProp(node, "property");
      parts.unshift(prop?.["value"] === 0 ? "0" : (keyOf(node, "property", this.bindings) ?? ""));
      return getNodeProp(node, "object");
    }
    if (node.type === "SequenceExpression")
      return getNodeArrayProp(node, "expressions").at(-1) ?? null;
    if (node.type === "CallExpression") {
      const callee = getNodeProp(node, "callee");
      if (callee && keyOf(callee, "property", this.bindings) === "extend")
        return getNodeProp(callee, "object");
    }
    return null;
  }

  method(callee: AstNode): string | null {
    const parts: string[] = [];
    const seen = new Set<AstNode>();
    let current: AstNode | null | string = callee;
    while (current && typeof current !== "string" && !seen.has(current)) {
      seen.add(current);
      const expr = unwrapExpr(current);
      const id = this.bindings.binding(expr);
      if (id && (this.nodeContexts.has(id) || this.bindings.imported(expr, ["test"])))
        this.nodeRunners.add(callee);
      current = this.step(expr, parts);
    }
    return typeof current === "string" ? modifier([current, ...parts]) : null;
  }

  register(node: AstNode, parsedText: string, callee: AstNode) {
    const args = getNodeArrayProp(node, "arguments");
    const last = args.at(-1);
    if (!last) return;
    const fn = this.bindings.value(last);
    if (!CALLBACKS.has(fn.type)) return;
    const param = contextParam(fn);
    if (param) this.contexts.add(param);
    if (param && this.nodeRunners.has(callee)) this.nodeContexts.add(param);
    const first = args[0];
    if (!first) return;
    const names = this.identities.get(fn) ?? [];
    const name =
      this.bindings.string(first) ??
      (first === last || this.bindings.value(first).type === "ObjectExpression"
        ? nameOf(getNodeProp(fn, "id"))
        : parsedText.slice(first.start, first.end));
    names.push(JSON.stringify([normalized(getNodeProp(node, "callee"), this.bindings), name]));
    this.identities.set(fn, names);
  }

  identity(node: AstNode): unknown[] {
    const chain: unknown[] = [];
    let current = this.bindings.parent.get(node);
    while (current) {
      const names = this.identities.get(current);
      if (names) chain.push(names);
      if (["IfStatement", "ConditionalExpression", "LogicalExpression"].includes(current.type)) {
        chain.push([
          current["operator"],
          normalized(getNodeProp(current, "test") ?? getNodeProp(current, "left"), this.bindings),
          current["alternate"] === node,
        ]);
      }
      node = current;
      current = this.bindings.parent.get(current);
    }
    return chain;
  }
}

export function normalized(node: AstNode | null, b: Bindings) {
  if (!node) return "";
  return JSON.stringify(b.value(node), (key, value: unknown) =>
    typeof value === "bigint"
      ? String(value) + "n"
      : ["start", "end", "raw", "loc", "range"].includes(key)
        ? undefined
        : value,
  );
}

function knownFalse(value: AstNode, b: Bindings): boolean {
  const v = b.value(value);
  if (v.type === "Literal") return v["value"] === false || v["value"] === null || v["value"] === 0;
  if (v.type === "Identifier") return nameOf(v) === "undefined" && !b.binding(v);
  const arg = getNodeProp(v, "argument");
  return v["operator"] === "!" && arg?.type === "Literal" && Boolean(arg["value"]);
}

function option(prop: AstNode, b: Bindings): [string, AstNode] | null {
  const key = keyOf(prop, "key", b);
  const val = getNodeProp(prop, "value");
  if (!key || !val) return ["computed", prop];
  if (OPTIONS.has(key) && !knownFalse(val, b)) return [key, val];
  if (key === "retry" && Number(val["value"]) > 3) return [key, val];
  return null;
}

function stringName(v: AstNode, b: Bindings) {
  return (
    v.type === "TemplateLiteral" ||
    b.string(v) !== null ||
    (v["operator"] === "+" &&
      (b.string(getNodeProp(v, "left")) !== null || b.string(getNodeProp(v, "right")) !== null))
  );
}

function loopName(id: AstNode, b: Bindings) {
  const parent = b.parent.get(id);
  const tuple = parent?.type === "ArrayPattern";
  const loop = parentLoop(tuple ? b.parent.get(parent) : parent, b);
  if (!loop) return false;
  if (loop.type === "ForInStatement") return !tuple;
  const right = getNodeProp(loop, "right");
  if (loop.type !== "ForOfStatement" || !right) return false;
  if (!tuple && stringArray(right, b)) return true;
  return stringElements(b.value(right), tuple ? parent : null, id, b);
}
function parentLoop(decl: AstNode | undefined, b: Bindings) {
  const statement = decl && b.parent.get(decl);
  const loop = statement && b.parent.get(statement);
  return loop && loop["left"] === statement ? loop : null;
}

function stringArray(expr: AstNode, b: Bindings) {
  const id = b.binding(unwrapExpr(expr));
  const annotation = id && getNodeProp(id, "typeAnnotation");
  const type = annotation && getNodeProp(annotation, "typeAnnotation");
  if (!type) return false;
  if (type.type === "TSArrayType")
    return getNodeProp(type, "elementType")?.type === "TSStringKeyword";
  const args = getNodeProp(type, "typeArguments");
  return (
    !!args &&
    ["Array", "ReadonlyArray"].includes(nameOf(getNodeProp(type, "typeName"))) &&
    getNodeArrayProp(args, "params")[0]?.type === "TSStringKeyword"
  );
}
function stringElements(source: AstNode, parent: AstNode | null, id: AstNode, b: Bindings) {
  const tuple = parent !== null;
  if (source.type === "ArrayExpression")
    return !tuple && getNodeArrayProp(source, "elements").every((e) => stringName(b.value(e), b));
  const fn = getNodeProp(source, "callee");
  const obj = fn && getNodeProp(fn, "object");
  if (!fn || !obj || nameOf(obj) !== "Object" || b.binding(obj)) return false;
  return tuple
    ? staticMemberName(fn) === "entries" &&
        Array.isArray(parent["elements"]) &&
        parent["elements"][0] === id
    : staticMemberName(fn) === "keys";
}

function named(arg: AstNode, b: Bindings) {
  const id = b.binding(unwrapExpr(arg));
  const type = id && getNodeProp(id, "typeAnnotation");
  if (type && getNodeProp(type, "typeAnnotation")?.type === "TSStringKeyword") return true;
  return (id && loopName(id, b)) || stringName(b.value(arg), b);
}

function optionCandidates(args: readonly AstNode[], b: Bindings, nodeRunner: boolean) {
  const result: AstNode[] = [];
  for (const [i, arg] of args.slice(0, 2).entries()) {
    const value = b.value(arg);
    if (value.type === "ObjectExpression") result.push(value);
    else if (
      nodeRunner &&
      !CALLBACKS.has(value.type) &&
      (i === 1 ? args.length > 2 : args.length === 2 && !named(arg, b))
    )
      result.push(value);
  }
  return result;
}

export function options(
  args: readonly AstNode[],
  b: Bindings,
  nodeRunner: boolean,
): [string, AstNode][] {
  const hits: [string, AstNode][] = [];
  const todo = optionCandidates(args, b, nodeRunner);
  const seen = new Set<AstNode>();
  while (todo.length) {
    const obj = todo.pop();
    if (!obj || seen.has(obj)) continue;
    seen.add(obj);
    if (obj.type !== "ObjectExpression") {
      hits.push(["opaque options", obj]);
      continue;
    }
    for (const prop of getNodeArrayProp(obj, "properties")) {
      const spread = getNodeProp(prop, "argument");
      if (spread) todo.push(b.value(spread));
      else {
        const hit = option(prop, b);
        if (hit) hits.push(hit);
      }
    }
  }
  return hits;
}
