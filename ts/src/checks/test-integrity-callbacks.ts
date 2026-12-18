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

function checkExit(node: AstNode, b: Bindings): boolean {
  const callee = getNodeProp(node, "callee");
  if (
    !callee ||
    staticMemberName(callee) !== "exit" ||
    nameOf(getNodeProp(callee, "object")) !== "process"
  )
    return false;
  const arg = getNodeArrayProp(node, "arguments")[0];
  return !arg || b.value(arg)["value"] === 0;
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
  ctx: RunnerBindings,
  parsed: ParsedSource,
): Finding[] {
  const b = ctx.bindings;
  const args = getNodeArrayProp(node, "arguments");
  const first = args[0] ?? null;
  const runner = normalized(getNodeProp(node, "callee") ?? getNodeProp(node, "tag"), b);
  if (method === "runner" || method === "run") {
    return options(args, b).map(([key, expr]) =>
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
  const findings: Finding[] = [];
  for (const node of b.parent.keys()) {
    if (node.type === "Literal" && typeof node["value"] === "string" && filters(node["value"]))
      findings.push(skip(parsed, node, "runner filter", node["value"]));
    if (node.type !== "CallExpression" && node.type !== "TaggedTemplateExpression") continue;
    if (checkExit(node, b)) findings.push(skip(parsed, node, "process.exit", ctx.identity(node)));
    for (const callee of callees(node)) {
      calls.push({ node, callee });
      if (ctx.method(callee) === "runner") ctx.register(node, parsed.text);
    }
  }
  for (const { node, callee } of calls) {
    const method = ctx.method(callee);
    if (method) findings.push(...checkMethod(node, method, ctx, parsed));
  }
  return findings;
}

export function sourceScriptFilters(parsed: ParsedSource) {
  const b = bindingsFor(parsed.program);
  const result: Finding[] = [];
  for (const [node, parent] of b.parent) {
    if (parent.type === "BinaryExpression" && parent["operator"] === "+") continue;
    if (!["Literal", "TemplateLiteral", "BinaryExpression"].includes(node.type)) continue;
    const value = b.string(node);
    if (value && filters(value)) result.push(skip(parsed, node, "runner filter", value));
  }
  return result;
}
