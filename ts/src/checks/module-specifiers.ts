import {
  getNodeProp,
  getNodeArrayProp,
  offsetToLine,
  type AstNode,
  type ParsedSource,
} from "../syntax.ts";
import { bindingsFor, nameOf } from "./bindings.ts";

function sourceOf(node: AstNode): AstNode | null {
  if (
    [
      "ImportExpression",
      "ImportDeclaration",
      "ExportNamedDeclaration",
      "ExportAllDeclaration",
      "TSImportType",
    ].includes(node.type)
  )
    return getNodeProp(node, "source") ?? getNodeProp(node, "argument");
  if (node.type === "TSExternalModuleReference") return getNodeProp(node, "expression");
  if (node.type === "CallExpression" && nameOf(getNodeProp(node, "callee")) === "require")
    return getNodeArrayProp(node, "arguments")[0] ?? null;
  return null;
}

export interface SpecifierRef {
  readonly spec: string;
  readonly line: number;
}
const cache = new WeakMap<ParsedSource, readonly SpecifierRef[]>();
export function collectModuleSpecifiers(parsed: ParsedSource): readonly SpecifierRef[] {
  const prior = cache.get(parsed);
  if (prior) return prior;
  const bindings = bindingsFor(parsed.program);
  const results: SpecifierRef[] = [];
  for (const node of bindings.parent.keys()) {
    const expr = sourceOf(node);
    if (!expr) continue;
    const spec = bindings.string(expr);
    if (spec !== null)
      results.push({ spec, line: offsetToLine(parsed.lineStarts, node.start ?? 0) });
  }
  cache.set(parsed, results);
  return results;
}
