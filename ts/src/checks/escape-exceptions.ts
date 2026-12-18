import {
  getNodeProp,
  getNodeArrayProp,
  staticMemberName,
  staticStringValue,
  type AstNode,
} from "../syntax.ts";
import { nameOf, type Bindings } from "./bindings.ts";

function callsResolve(value: AstNode, bindings: Bindings): boolean {
  const member = bindings.parent.get(value);
  if (!member || member["object"] !== value || staticMemberName(member) !== "resolve") return false;
  const call = bindings.parent.get(member);
  return call?.type === "CallExpression" && call["callee"] === member;
}

function isFactory(callee: AstNode, bindings: Bindings): boolean {
  const member = callee.type === "MemberExpression";
  const local = member ? getNodeProp(callee, "object") : callee;
  const id = local ? bindings.binding(local) : undefined;
  const item = id ? bindings.parent.get(id) : undefined;
  if (!item) return false;
  const decl = bindings.parent.get(item);
  if (!decl || staticStringValue(getNodeProp(decl, "source")) !== "node:module") return false;
  if (member)
    return (
      ["ImportDefaultSpecifier", "ImportNamespaceSpecifier"].includes(item.type) &&
      staticMemberName(callee) === "createRequire"
    );
  return nameOf(getNodeProp(item, "imported")) === "createRequire";
}

export function resolutionOnly(node: AstNode, bindings: Bindings): boolean {
  const callee = getNodeProp(node, "callee");
  if (!callee || node.type !== "CallExpression" || !isFactory(callee, bindings)) return false;
  if (callsResolve(node, bindings)) return true;
  return nonescapingConst(node, bindings);
}
function nonescapingConst(node: AstNode, bindings: Bindings) {
  const decl = bindings.parent.get(node);
  if (decl?.type !== "VariableDeclarator") return false;
  const parent = bindings.parent.get(decl);
  if (
    parent?.["kind"] !== "const" ||
    bindings.parent.get(parent)?.type === "ExportNamedDeclaration"
  )
    return false;
  const id = getNodeProp(decl, "id");
  if (id?.type !== "Identifier") return false;
  const refs = bindings.references.get(id);
  return !!refs?.length && refs.every((ref) => callsResolve(ref, bindings));
}

const typePositions = new Set([
  "TSTypeQuery",
  "TSPropertySignature",
  "TSMethodSignature",
  "TSTypeReference",
  "TSTypeAnnotation",
  "TSIndexedAccessType",
  "TSTypeLiteral",
]);
function inTypePosition(ref: AstNode, bindings: Bindings): boolean {
  const parent = bindings.parent.get(ref);
  return (
    !!parent &&
    (typePositions.has(parent.type) ||
      parent["exportKind"] === "type" ||
      (parent.type === "ExportSpecifier" && bindings.parent.get(parent)?.["exportKind"] === "type"))
  );
}

function validBrand(decl: AstNode, bindings: Bindings): boolean {
  const id = getNodeProp(decl, "id");
  if (!id || id.type !== "Identifier") return false;
  const name = nameOf(id);
  if (
    name in globalThis ||
    [
      "require",
      "module",
      "exports",
      "window",
      "document",
      "self",
      "__filename",
      "__dirname",
    ].includes(name)
  )
    return false;
  const ann = getNodeProp(id, "typeAnnotation");
  const op = ann ? getNodeProp(ann, "typeAnnotation") : null;
  if (
    op?.["operator"] !== "unique" ||
    getNodeProp(op, "typeAnnotation")?.type !== "TSSymbolKeyword"
  )
    return false;
  const refs = bindings.references.get(id);
  return !!refs?.length && refs.every((ref) => inTypePosition(ref, bindings));
}

export function isBrand(node: AstNode, bindings: Bindings): boolean {
  if (node.type !== "VariableDeclaration" || node["kind"] !== "const") return false;
  const parent = bindings.parent.get(node);
  if (
    parent?.type !== "Program" ||
    !getNodeArrayProp(parent, "body").some((s) => /^(?:Import|Export)/.test(s.type))
  )
    return false;
  return getNodeArrayProp(node, "declarations").every((d) => validBrand(d, bindings));
}

export function hasImplementation(node: AstNode, bindings: Bindings): boolean {
  const name = nameOf(getNodeProp(node, "id"));
  const parent = bindings.parent.get(node);
  const scope = parent?.type.startsWith("Export") ? bindings.parent.get(parent) : parent;
  if (!scope || !name) return false;
  return getNodeArrayProp(scope, "body").some((stmt) => {
    const fn = getNodeProp(stmt, "declaration") ?? stmt;
    return (
      fn.type === "FunctionDeclaration" && nameOf(getNodeProp(fn, "id")) === name && !!fn["body"]
    );
  });
}
