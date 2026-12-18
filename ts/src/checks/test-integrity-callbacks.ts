import { createFinding, type Finding } from "../findings.ts";
import {
  getNodeArrayProp,
  getNodeProp,
  offsetToLine,
  staticMemberName,
  unwrapExpr,
  type AstNode,
  type ParsedSource,
} from "../syntax.ts";
import { bindingsFor, nameOf, type Bindings } from "./bindings.ts";
import { normalized, options, RunnerBindings } from "./test-integrity-bindings.ts";

function skip(parsed: ParsedSource, node: AstNode, flag: string, identity: unknown) {
  return createFinding({
    rule: "no-unapproved-test-skip",
    path: parsed.relPath,
    line: offsetToLine(parsed.lineStarts, node.start ?? 0),
    symbol: flag,
    fingerprint: JSON.stringify([flag, identity]),
    message: "Test modifier or option '" + flag + "' can skip, isolate or mask failing tests.",
  });
}

export function filters(text: string) {
  return /(?:^|[\s="'])--test-(?:skip-pattern|name-pattern|only)(?:[=\s"']|$)/.test(text);
}

function processObject(node: AstNode | null, b: Bindings) {
  if (!node) return false;
  const obj = b.value(node);
  return (
    nameOf(obj) === "process" ||
    b.imported(obj, ["process"]) === "default" ||
    (staticMemberName(obj) === "process" && nameOf(getNodeProp(obj, "object")) === "globalThis")
  );
}

function exits(callee: AstNode, b: Bindings) {
  const fn = b.value(callee);
  if (staticMemberName(fn) === "exit") return processObject(getNodeProp(fn, "object"), b);
  if (b.imported(fn, ["process"]) === "exit") return true;
  const prop = b.declaration(fn);
  if (prop?.type !== "Property" || nameOf(getNodeProp(prop, "key")) !== "exit") return false;
  const pattern = b.parent.get(prop);
  const decl = pattern && b.parent.get(pattern);
  return !!decl && processObject(getNodeProp(decl, "init"), b);
}

function checkExit(node: AstNode, b: Bindings): boolean {
  const callee = getNodeProp(node, "callee");
  if (!callee || !exits(callee, b)) return false;
  const arg = getNodeArrayProp(node, "arguments")[0];
  const code = arg && b.value(arg)["value"];
  return typeof code !== "number" || code === 0;
}

function emptyTable(node: AstNode, b: Bindings) {
  const first = getNodeArrayProp(node, "arguments")[0];
  const table = first ? b.value(first) : null;
  if (table?.type === "ArrayExpression") return getNodeArrayProp(table, "elements").length === 0;
  const quasi = getNodeProp(node, "quasi");
  return !!quasi && (b.string(quasi)?.trim().split(/\r?\n/).length ?? 2) <= 1;
}

function checkMethod(
  node: AstNode,
  method: string,
  callee: AstNode,
  ctx: RunnerBindings,
  parsed: ParsedSource,
): Finding[] {
  const b = ctx.bindings;
  const args = getNodeArrayProp(node, "arguments");
  const first = args[0] ?? null;
  const runner = normalized(getNodeProp(node, "callee") ?? getNodeProp(node, "tag"), b);
  if (method === "runner" || method === "run") {
    return options(args, b, ctx.nodeRunners.has(callee)).map(([key, expr]) =>
      skip(parsed, node, key, [
        runner,
        ctx.identity(node),
        normalized(first, b),
        normalized(expr, b),
      ]),
    );
  }
  if (method === "stubEnv" && b.string(first) !== "VITEST") return [];
  if (["each", "for"].includes(method) && !emptyTable(node, b)) return [];
  const outer = b.parent.get(node);
  const name = outer?.["callee"] === node ? getNodeArrayProp(outer, "arguments")[0] : null;
  const values = args
    .filter((arg) => !arg.type.includes("Function"))
    .map((arg) => normalized(arg, b));
  return [
    skip(parsed, node, method, [runner, ctx.identity(node), normalized(name ?? null, b), values]),
  ];
}

function callees(node: AstNode): AstNode[] {
  const expr = getNodeProp(node, "callee") ?? getNodeProp(node, "tag");
  if (!expr) return [];
  const callee = unwrapExpr(expr);
  if (callee.type !== "ConditionalExpression") return [callee];
  return [getNodeProp(callee, "consequent"), getNodeProp(callee, "alternate")].filter(
    (n): n is AstNode => !!n,
  );
}

export function runnerChecks(parsed: ParsedSource, b: Bindings): Finding[] {
  const ctx = new RunnerBindings(b);
  const calls: { node: AstNode; callee: AstNode }[] = [];
  const findings = sourceScriptFilters(parsed);
  for (const node of b.parent.keys()) {
    if (node.type !== "CallExpression" && node.type !== "TaggedTemplateExpression") continue;
    if (checkExit(node, b)) findings.push(skip(parsed, node, "process.exit", ctx.identity(node)));
    for (const callee of callees(node)) {
      calls.push({ node, callee });
    }
  }
  const registered = new Set<AstNode>();
  let size = 0;
  do {
    size = ctx.contexts.size;
    for (const { node, callee } of calls) {
      if (registered.has(node) || ctx.method(callee) !== "runner") continue;
      registered.add(node);
      ctx.register(node, parsed.text, callee);
    }
  } while (ctx.contexts.size > size);
  for (const { node, callee } of calls) {
    const method = ctx.method(callee);
    if (method) findings.push(...checkMethod(node, method, callee, ctx, parsed));
  }
  return findings;
}

const SPAWN = new Set([
  "spawn",
  "spawnSync",
  "exec",
  "execSync",
  "execFile",
  "execFileSync",
  "fork",
]);

function filterInputs(node: AstNode, b: Bindings) {
  if (node.type === "CallExpression") {
    const callee = getNodeProp(node, "callee");
    if (!callee) return [];
    const name =
      b.imported(callee, ["child_process"]) ?? staticMemberName(callee) ?? nameOf(callee);
    return SPAWN.has(name) ? getNodeArrayProp(node, "arguments") : [];
  }
  return environmentInputs(node);
}

function environmentInputs(node: AstNode) {
  const assignment = node.type === "AssignmentExpression";
  if (!assignment && node.type !== "Property") return [];
  const key = getNodeProp(node, assignment ? "left" : "key");
  const value = getNodeProp(node, assignment ? "right" : "value");
  return value && key && (staticMemberName(key) ?? nameOf(key)) === "NODE_OPTIONS" ? [value] : [];
}

export function sourceScriptFilters(parsed: ParsedSource) {
  const b = bindingsFor(parsed.program);
  const result: Finding[] = [];
  for (const node of b.parent.keys()) {
    const args = filterInputs(node, b);
    for (const arg of args) {
      const v = b.value(arg);
      const items = v.type === "ArrayExpression" ? getNodeArrayProp(v, "elements") : [v];
      for (const item of items) {
        const value = b.string(item);
        if (value && filters(value)) result.push(skip(parsed, node, "runner filter", value));
      }
    }
  }
  return result;
}
