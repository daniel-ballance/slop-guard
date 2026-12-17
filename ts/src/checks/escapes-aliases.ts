/**
 * Alias resolution and runtime/global escape helpers for `checkEscapes`.
 */

import {
  getNodeArrayProp,
  getNodeProp,
  getStringProp,
  staticMemberName,
  staticStringValue,
  unwrapExpr,
  walkAst,
  type AstNode,
} from "../syntax.ts";

export interface EscapeAliases {
  readonly evalAliases: ReadonlySet<string>;
  readonly globalAliases: ReadonlySet<string>;
  readonly reflectAliases: ReadonlySet<string>;
}

interface MutableEscapeAliases {
  readonly evalAliases: Set<string>;
  readonly globalAliases: Set<string>;
  readonly reflectAliases: Set<string>;
}

const GLOBAL_OBJECT_NAMES = new Set(["globalThis", "window", "self", "global"]);
const DIRECT_EVAL_NAMES = new Set(["eval", "Function", "require", "createRequire"]);
const BUILTIN_PROTOTYPES = new Set([
  "Object",
  "Array",
  "Function",
  "String",
  "Number",
  "Boolean",
  "Promise",
  "Map",
  "Set",
]);
const CALL_FORWARDERS = new Set(["call", "apply", "bind"]);
const FUNCTION_LITERAL_TYPES = new Set([
  "ArrowFunctionExpression",
  "FunctionExpression",
  "ObjectExpression",
]);

function recordImportEscapeAliases(stmt: AstNode, evalAliases: Set<string>): void {
  const spec = staticStringValue(getNodeProp(stmt, "source"));
  if (spec !== "node:module" && spec !== "module") {
    return;
  }
  for (const item of getNodeArrayProp(stmt, "specifiers")) {
    const impName = getStringProp(getNodeProp(item, "imported") ?? { type: "" }, "name");
    const locName = getStringProp(getNodeProp(item, "local") ?? { type: "" }, "name");
    if (impName === "createRequire" && locName !== null) {
      evalAliases.add(locName);
    }
  }
}

function recordIdentifierAlias(
  localName: string,
  initName: string,
  state: MutableEscapeAliases,
): void {
  if (state.evalAliases.has(initName)) {
    state.evalAliases.add(localName);
  } else if (state.globalAliases.has(initName)) {
    state.globalAliases.add(localName);
  } else if (state.reflectAliases.has(initName)) {
    state.reflectAliases.add(localName);
  }
}

function recordGlobalDestructuredEval(pattern: AstNode, evalAliases: Set<string>): void {
  for (const prop of getNodeArrayProp(pattern, "properties")) {
    const key = getNodeProp(prop, "key");
    const val = getNodeProp(prop, "value");
    const keyName = key !== null ? (getStringProp(key, "name") ?? staticStringValue(key)) : null;
    const valName = val?.type === "Identifier" ? getStringProp(val, "name") : null;
    if (valName !== null && (keyName === "eval" || keyName === "Function")) {
      evalAliases.add(valName);
    }
  }
}

function recordDeclaratorAliases(decl: AstNode, state: MutableEscapeAliases): void {
  const initRaw = getNodeProp(decl, "init");
  const idNode = getNodeProp(decl, "id");
  if (initRaw === null || idNode === null) {
    return;
  }
  const init = unwrapExpr(initRaw);
  const initName = init.type === "Identifier" ? getStringProp(init, "name") : null;
  if (initName === null) {
    return;
  }
  if (idNode.type === "Identifier") {
    const locName = getStringProp(idNode, "name");
    if (locName !== null) {
      recordIdentifierAlias(locName, initName, state);
    }
  } else if (idNode.type === "ObjectPattern" && state.globalAliases.has(initName)) {
    recordGlobalDestructuredEval(idNode, state.evalAliases);
  }
}

/**
 * Collect local aliases for eval/Function/createRequire, globalThis, and Reflect in one module.
 */
export function collectEscapeAliases(program: AstNode): EscapeAliases {
  const state: MutableEscapeAliases = {
    evalAliases: new Set(DIRECT_EVAL_NAMES),
    globalAliases: new Set(GLOBAL_OBJECT_NAMES),
    reflectAliases: new Set(["Reflect"]),
  };

  for (const stmt of getNodeArrayProp(program, "body")) {
    if (stmt.type === "ImportDeclaration") {
      recordImportEscapeAliases(stmt, state.evalAliases);
    }
  }
  walkAst(program, (node) => {
    if (node.type === "VariableDeclarator") {
      recordDeclaratorAliases(node, state);
    }
  });
  return state;
}

/**
 * Return true if an expression resolves to globalThis/window/self/global or a chained alias thereof.
 */
export function isGlobalObjectNode(node: AstNode | null, aliases: EscapeAliases): boolean {
  if (node === null) {
    return false;
  }
  const inner = unwrapExpr(node);
  if (inner.type === "Identifier") {
    return aliases.globalAliases.has(getStringProp(inner, "name") ?? "");
  }
  if (inner.type === "MemberExpression") {
    const propName = staticMemberName(inner);
    return (
      propName !== null &&
      GLOBAL_OBJECT_NAMES.has(propName) &&
      isGlobalObjectNode(getNodeProp(inner, "object"), aliases)
    );
  }
  return false;
}

/**
 * Return true if a member chain's root object is a global object or built-in `.prototype`.
 */
export function isGlobalOrPrototypeMember(node: AstNode | null, aliases: EscapeAliases): boolean {
  if (node === null) {
    return false;
  }
  const inner = unwrapExpr(node);
  if (inner.type !== "MemberExpression") {
    return false;
  }
  const obj = getNodeProp(inner, "object");
  if (isGlobalObjectNode(obj, aliases)) {
    return true;
  }
  if (obj === null) {
    return false;
  }
  const unwrappedObj = unwrapExpr(obj);
  if (unwrappedObj.type !== "MemberExpression") {
    return false;
  }
  const base = getNodeProp(unwrappedObj, "object");
  if (
    staticMemberName(unwrappedObj) === "prototype" &&
    base?.type === "Identifier" &&
    BUILTIN_PROTOTYPES.has(getStringProp(base, "name") ?? "")
  ) {
    return true;
  }
  return isGlobalOrPrototypeMember(unwrappedObj, aliases);
}

function isModuleRequireMember(obj: AstNode | null, propName: string): boolean {
  if (propName === "createRequire") {
    return true;
  }
  if (propName !== "require" || obj === null) {
    return false;
  }
  const unwrapped = unwrapExpr(obj);
  return unwrapped.type === "Identifier" && getStringProp(unwrapped, "name") === "module";
}

function resolveMemberEvalCallee(node: AstNode, aliases: EscapeAliases): string | null {
  const obj = getNodeProp(node, "object");
  const propName = staticMemberName(node);
  if (propName === null) {
    return null;
  }
  if (isGlobalObjectNode(obj, aliases) && (propName === "eval" || propName === "Function")) {
    return `globalThis.${propName}`;
  }
  if (isModuleRequireMember(obj, propName)) {
    return propName;
  }
  if (
    propName === "constructor" &&
    obj !== null &&
    FUNCTION_LITERAL_TYPES.has(unwrapExpr(obj).type)
  ) {
    return "Function.constructor";
  }
  return CALL_FORWARDERS.has(propName) && obj !== null
    ? isEvalOrFunctionCallee(obj, aliases)
    : null;
}

function resolveArrayElementEval(obj: AstNode | null, aliases: EscapeAliases): string | null {
  const unwrappedObj = obj !== null ? unwrapExpr(obj) : null;
  if (unwrappedObj?.type !== "ArrayExpression") {
    return null;
  }
  for (const el of getNodeArrayProp(unwrappedObj, "elements")) {
    const hit = isEvalOrFunctionCallee(el, aliases);
    if (hit !== null) {
      return hit;
    }
  }
  return null;
}

/**
 * Resolve direct, aliased, parenthesized, cast, sequence, or `.call`-forwarded eval/Function callees.
 */
export function isEvalOrFunctionCallee(callee: AstNode, aliases: EscapeAliases): string | null {
  const inner = unwrapExpr(callee);
  if (inner.type === "Identifier") {
    const name = getStringProp(inner, "name");
    return name !== null && aliases.evalAliases.has(name) ? name : null;
  }
  if (inner.type === "SequenceExpression") {
    const exprs = getNodeArrayProp(inner, "expressions");
    const last = exprs[exprs.length - 1] ?? null;
    return last !== null ? isEvalOrFunctionCallee(last, aliases) : null;
  }
  if (inner.type !== "MemberExpression") {
    return null;
  }
  return (
    resolveArrayElementEval(getNodeProp(inner, "object"), aliases) ??
    resolveMemberEvalCallee(inner, aliases)
  );
}

/**
 * Unwrap TSParenthesizedType nodes when inspecting double-cast targets.
 */
export function unwrapTypeParens(node: AstNode | null): AstNode | null {
  let cur = node;
  while (cur !== null && cur.type === "TSParenthesizedType") {
    cur = getNodeProp(cur, "typeAnnotation");
  }
  return cur;
}
