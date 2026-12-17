/**
 * React import, alias, destructured binding, and lexical-scope resolution for React guardrails.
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

export const BANNED_EFFECT_HOOKS = new Set(["useEffect", "useLayoutEffect", "useInsertionEffect"]);
export const MANUAL_MEMO_HOOKS = new Set(["useMemo", "useCallback", "memo"]);
const CALL_FORWARDERS = new Set(["call", "apply", "bind"]);

export interface ReactBindings {
  readonly reactNamespaces: ReadonlySet<string>;
  readonly effectAliases: ReadonlyMap<string, string>;
  readonly memoAliases: ReadonlyMap<string, string>;
  readonly createElementAliases: ReadonlySet<string>;
}

interface MutableReactBindings {
  readonly reactNamespaces: Set<string>;
  readonly effectAliases: Map<string, string>;
  readonly memoAliases: Map<string, string>;
  readonly createElementAliases: Set<string>;
}

export interface ResolvedReactCall {
  readonly kind: "effect" | "memo" | "createElement";
  readonly hook: string;
}

/**
 * Return true if an import specifier points at React core (including subpath index/cjs entrypoints).
 */
export function isReactCoreSpecifier(spec: string | null): boolean {
  if (spec === null) {
    return false;
  }
  return spec === "react" || /^react\/(?:index(?:\.[cm]?js)?|cjs\/react\.)/i.test(spec);
}

function classifyReactExportName(
  importedName: string,
  localName: string,
  state: MutableReactBindings,
): void {
  if (BANNED_EFFECT_HOOKS.has(importedName)) {
    state.effectAliases.set(localName, importedName);
  }
  if (MANUAL_MEMO_HOOKS.has(importedName)) {
    state.memoAliases.set(localName, importedName);
  }
  if (importedName === "createElement" || importedName === "cloneElement") {
    state.createElementAliases.add(localName);
  }
}

function collectImportBindings(program: AstNode, state: MutableReactBindings): void {
  for (const stmt of getNodeArrayProp(program, "body")) {
    if (stmt.type !== "ImportDeclaration") {
      continue;
    }
    if (!isReactCoreSpecifier(staticStringValue(getNodeProp(stmt, "source")))) {
      continue;
    }
    for (const item of getNodeArrayProp(stmt, "specifiers")) {
      const localName = getStringProp(getNodeProp(item, "local") ?? { type: "" }, "name");
      if (localName === null) {
        continue;
      }
      if (item.type === "ImportDefaultSpecifier" || item.type === "ImportNamespaceSpecifier") {
        state.reactNamespaces.add(localName);
        continue;
      }
      const importedName = getStringProp(getNodeProp(item, "imported") ?? { type: "" }, "name");
      if (importedName === "default") {
        state.reactNamespaces.add(localName);
      } else if (importedName !== null) {
        classifyReactExportName(importedName, localName, state);
      }
    }
  }
}

function copyIdentifierAlias(
  localName: string,
  srcName: string,
  state: MutableReactBindings,
): void {
  if (state.reactNamespaces.has(srcName)) {
    state.reactNamespaces.add(localName);
  }
  const eff = state.effectAliases.get(srcName);
  if (eff !== undefined) {
    state.effectAliases.set(localName, eff);
  }
  const memo = state.memoAliases.get(srcName);
  if (memo !== undefined) {
    state.memoAliases.set(localName, memo);
  }
  if (state.createElementAliases.has(srcName)) {
    state.createElementAliases.add(localName);
  }
}

function recordAliasFromExpr(localName: string, expr: AstNode, state: MutableReactBindings): void {
  const unwrapped = unwrapExpr(expr);
  if (unwrapped.type === "Identifier") {
    const srcName = getStringProp(unwrapped, "name");
    if (srcName !== null) {
      copyIdentifierAlias(localName, srcName, state);
    }
    return;
  }
  if (unwrapped.type !== "MemberExpression") {
    return;
  }
  const objRaw = getNodeProp(unwrapped, "object");
  const obj = objRaw !== null ? unwrapExpr(objRaw) : null;
  const objName = obj?.type === "Identifier" ? getStringProp(obj, "name") : null;
  const member = staticMemberName(unwrapped);
  if (objName !== null && state.reactNamespaces.has(objName) && member !== null) {
    classifyReactExportName(member, localName, state);
  }
}

function recordObjectDestructure(pattern: AstNode, state: MutableReactBindings): void {
  for (const prop of getNodeArrayProp(pattern, "properties")) {
    const key = getNodeProp(prop, "key");
    const val = getNodeProp(prop, "value");
    const keyName = key !== null ? (getStringProp(key, "name") ?? staticStringValue(key)) : null;
    const valName = val?.type === "Identifier" ? getStringProp(val, "name") : null;
    if (keyName !== null && valName !== null) {
      classifyReactExportName(keyName, valName, state);
    }
  }
}

function inspectVariableAlias(node: AstNode, state: MutableReactBindings): void {
  const init = getNodeProp(node, "init");
  const idNode = getNodeProp(node, "id");
  if (init === null || idNode === null) {
    return;
  }
  if (idNode.type === "Identifier") {
    const localName = getStringProp(idNode, "name");
    if (localName !== null) {
      recordAliasFromExpr(localName, init, state);
    }
    return;
  }
  const unwrapped = unwrapExpr(init);
  const initName = unwrapped.type === "Identifier" ? getStringProp(unwrapped, "name") : null;
  if (initName !== null && state.reactNamespaces.has(initName) && idNode.type === "ObjectPattern") {
    recordObjectDestructure(idNode, state);
  }
}

function inspectAliasNode(node: AstNode, state: MutableReactBindings): void {
  if (node.type === "AssignmentPattern") {
    const left = getNodeProp(node, "left");
    const right = getNodeProp(node, "right");
    const leftName = left?.type === "Identifier" ? getStringProp(left, "name") : null;
    if (leftName !== null && right !== null) {
      recordAliasFromExpr(leftName, right, state);
    }
  } else if (node.type === "VariableDeclarator") {
    inspectVariableAlias(node, state);
  }
}

/**
 * Collect all direct, aliased, namespace, default, destructured, and default-param React bindings.
 */
export function collectReactBindings(program: AstNode): ReactBindings {
  const state: MutableReactBindings = {
    reactNamespaces: new Set<string>(),
    effectAliases: new Map<string, string>(),
    memoAliases: new Map<string, string>(),
    createElementAliases: new Set<string>(),
  };
  collectImportBindings(program, state);
  walkAst(program, (node) => {
    inspectAliasNode(node, state);
  });
  return state;
}

function collectShadowedParams(parents: readonly AstNode[]): ReadonlySet<string> {
  const shadowed = new Set<string>();
  for (const ancestor of parents) {
    if (
      ancestor.type !== "FunctionDeclaration" &&
      ancestor.type !== "FunctionExpression" &&
      ancestor.type !== "ArrowFunctionExpression"
    ) {
      continue;
    }
    for (const param of getNodeArrayProp(ancestor, "params")) {
      if (param.type === "Identifier") {
        const name = getStringProp(param, "name");
        if (name !== null) {
          shadowed.add(name);
        }
      }
    }
  }
  return shadowed;
}

function classifyMemberHook(memberName: string): ResolvedReactCall | null {
  if (BANNED_EFFECT_HOOKS.has(memberName)) {
    return { kind: "effect", hook: memberName };
  }
  if (MANUAL_MEMO_HOOKS.has(memberName)) {
    return { kind: "memo", hook: memberName };
  }
  return memberName === "createElement" || memberName === "cloneElement"
    ? { kind: "createElement", hook: memberName }
    : null;
}

function resolveIdentifierHook(
  name: string,
  shadowed: ReadonlySet<string>,
  bindings: ReactBindings,
): ResolvedReactCall | null {
  if (shadowed.has(name)) {
    return null;
  }
  const effect = bindings.effectAliases.get(name);
  if (effect !== undefined) {
    return { kind: "effect", hook: effect };
  }
  const memo = bindings.memoAliases.get(name);
  if (memo !== undefined) {
    return { kind: "memo", hook: memo };
  }
  return bindings.createElementAliases.has(name)
    ? { kind: "createElement", hook: "createElement" }
    : null;
}

function resolveMemberCalleeHook(
  memberNode: AstNode,
  parents: readonly AstNode[],
  shadowed: ReadonlySet<string>,
  bindings: ReactBindings,
): ResolvedReactCall | null {
  const memberName = staticMemberName(memberNode);
  const obj = getNodeProp(memberNode, "object");
  if (memberName === null || obj === null) {
    return null;
  }
  if (CALL_FORWARDERS.has(memberName)) {
    return resolveReactCallee(obj, parents, bindings);
  }
  const objUnwrapped = unwrapExpr(obj);
  const objName = objUnwrapped.type === "Identifier" ? getStringProp(objUnwrapped, "name") : null;
  return objName !== null && !shadowed.has(objName) && bindings.reactNamespaces.has(objName)
    ? classifyMemberHook(memberName)
    : null;
}

/**
 * Resolve a CallExpression callee to a React effect, memo, or createElement invocation (scope-aware).
 */
export function resolveReactCallee(
  callee: AstNode,
  parents: readonly AstNode[],
  bindings: ReactBindings,
): ResolvedReactCall | null {
  const inner = unwrapExpr(callee);
  if (inner.type === "SequenceExpression") {
    const exprs = getNodeArrayProp(inner, "expressions");
    const last = exprs[exprs.length - 1] ?? null;
    return last !== null ? resolveReactCallee(last, parents, bindings) : null;
  }
  const shadowed = collectShadowedParams(parents);
  if (inner.type === "Identifier") {
    return resolveIdentifierHook(getStringProp(inner, "name") ?? "", shadowed, bindings);
  }
  return inner.type === "MemberExpression"
    ? resolveMemberCalleeHook(inner, parents, shadowed, bindings)
    : null;
}
