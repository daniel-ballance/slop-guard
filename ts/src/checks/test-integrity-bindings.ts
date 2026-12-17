/**
 * Local binding and source-scrape helpers for `checkTestIntegrity`.
 */

import type { SlopGuardConfig } from "../config.ts";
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

export const BANNED_TEST_MODIFIERS = new Set([
  "skip",
  "only",
  "todo",
  "fails",
  "failing",
  "skipIf",
  "runIf",
]);
const BANNED_TEST_OPTION_KEYS = new Set(["skip", "only", "todo", "fails"]);
const TEMP_TOKENS = new Set(["tmp", "temp", "tmpdir", "mkdtemp", "tempdir"]);
const NON_SOURCE_DATA_EXT_RE =
  /\.(?:json|md|markdown|yaml|yml|toml|txt|csv|sql|css|svg|png|lock)$/i;

export interface TestFileBindings {
  readonly runners: ReadonlySet<string>;
  readonly vitestNamespaces: ReadonlySet<string>;
  readonly bannedCalleeAliases: ReadonlyMap<string, string>;
  readonly stringConsts: ReadonlyMap<string, string>;
  readonly emptyArrays: ReadonlySet<string>;
  readonly bannedOptionVars: ReadonlyMap<string, string>;
}

interface MutableTestBindings {
  readonly runners: Set<string>;
  readonly vitestNamespaces: Set<string>;
  readonly bannedCalleeAliases: Map<string, string>;
  readonly stringConsts: Map<string, string>;
  readonly emptyArrays: Set<string>;
  readonly bannedOptionVars: Map<string, string>;
}

function isStaticFalsy(node: AstNode | null): boolean {
  if (node === null) {
    return true;
  }
  const inner = unwrapExpr(node);
  if (inner.type === "Literal") {
    return !inner["value"];
  }
  if (inner.type === "Identifier" && getStringProp(inner, "name") === "undefined") {
    return true;
  }
  if (inner.type === "UnaryExpression" && getStringProp(inner, "operator") === "!") {
    const arg = getNodeProp(inner, "argument");
    const argInner = arg !== null ? unwrapExpr(arg) : null;
    return argInner?.type === "Literal" && Boolean(argInner["value"]);
  }
  return false;
}

function classifyBannedOptionProp(prop: AstNode): string | null {
  if (prop.type !== "Property") {
    return null;
  }
  const key = getNodeProp(prop, "key");
  const keyName = key !== null ? (getStringProp(key, "name") ?? staticStringValue(key)) : null;
  const val = getNodeProp(prop, "value");
  if (keyName !== null && BANNED_TEST_OPTION_KEYS.has(keyName) && !isStaticFalsy(val)) {
    return keyName;
  }
  if (
    keyName === "retry" &&
    val?.type === "Literal" &&
    typeof val["value"] === "number" &&
    val["value"] > 3
  ) {
    return `retry:${String(val["value"])}`;
  }
  return null;
}

/**
 * Extract banned test option flag (`skip`, `only`, `todo`, `fails`, excessive `retry > 3`) from an ObjectExpression.
 */
export function findBannedOptionInObject(node: AstNode | null): string | null {
  if (node === null) {
    return null;
  }
  const inner = unwrapExpr(node);
  if (inner.type !== "ObjectExpression") {
    return null;
  }
  for (const prop of getNodeArrayProp(inner, "properties")) {
    const hit = classifyBannedOptionProp(prop);
    if (hit !== null) {
      return hit;
    }
  }
  return null;
}

function resolveMemberStepName(
  cur: AstNode,
  stringConsts: ReadonlyMap<string, string>,
): string | null {
  const direct = staticMemberName(cur);
  if (direct !== null || cur["computed"] !== true) {
    return direct;
  }
  const propNode = getNodeProp(cur, "property");
  const idName = propNode?.type === "Identifier" ? getStringProp(propNode, "name") : null;
  return idName !== null ? (stringConsts.get(idName) ?? null) : null;
}

/**
 * Collect member chain root and property names, resolving string-constant computed keys.
 */
export function collectMemberChainWithConsts(
  node: AstNode,
  stringConsts: ReadonlyMap<string, string>,
): { readonly root: string | null; readonly props: readonly string[] } {
  const props: string[] = [];
  let cur: AstNode | null = unwrapExpr(node);
  while (cur !== null && cur.type === "MemberExpression") {
    const prop = resolveMemberStepName(cur, stringConsts);
    if (prop !== null) {
      props.unshift(prop);
    }
    const obj = getNodeProp(cur, "object");
    cur = obj !== null ? unwrapExpr(obj) : null;
  }
  const root = cur?.type === "Identifier" ? getStringProp(cur, "name") : null;
  return { root, props };
}

function recordImportSpecifier(
  item: AstNode,
  sourceSpec: string,
  state: MutableTestBindings,
): void {
  const locName = getStringProp(getNodeProp(item, "local") ?? { type: "" }, "name");
  if (locName === null) {
    return;
  }
  if (item.type === "ImportDefaultSpecifier" && sourceSpec === "node:test") {
    state.runners.add(locName);
    state.vitestNamespaces.add(locName);
    return;
  }
  if (item.type === "ImportNamespaceSpecifier" || item.type === "ImportDefaultSpecifier") {
    state.vitestNamespaces.add(locName);
    return;
  }
  const impName = getStringProp(getNodeProp(item, "imported") ?? { type: "" }, "name");
  if (impName !== null && state.runners.has(impName)) {
    state.runners.add(locName);
  }
}

function recordVitestImports(program: AstNode, state: MutableTestBindings): void {
  for (const stmt of getNodeArrayProp(program, "body")) {
    if (stmt.type !== "ImportDeclaration") {
      continue;
    }
    const spec = staticStringValue(getNodeProp(stmt, "source"));
    if (spec !== "vitest" && spec !== "node:test") {
      continue;
    }
    for (const item of getNodeArrayProp(stmt, "specifiers")) {
      recordImportSpecifier(item, spec, state);
    }
  }
}

function isKnownRunnerRoot(root: string | null, state: MutableTestBindings): boolean {
  return root !== null && (state.runners.has(root) || state.vitestNamespaces.has(root));
}

function recordRunnerAliasInit(localName: string, init: AstNode, state: MutableTestBindings): void {
  if (init.type === "Identifier") {
    const srcName = getStringProp(init, "name");
    if (srcName !== null && state.runners.has(srcName)) {
      state.runners.add(localName);
    }
    return;
  }
  if (init.type === "MemberExpression") {
    const chain = collectMemberChainWithConsts(init, state.stringConsts);
    const badMod = chain.props.find((p) => BANNED_TEST_MODIFIERS.has(p));
    if (isKnownRunnerRoot(chain.root, state) && badMod !== undefined) {
      state.bannedCalleeAliases.set(localName, `${chain.root ?? "test"}.${badMod}`);
    }
    return;
  }
  if (init.type === "CallExpression") {
    const callee = getNodeProp(init, "callee");
    if (callee !== null) {
      const chain = collectMemberChainWithConsts(callee, state.stringConsts);
      if (
        isKnownRunnerRoot(chain.root, state) &&
        chain.props[chain.props.length - 1] === "extend"
      ) {
        state.runners.add(localName);
      }
    }
  }
}

function inspectTestDeclarator(node: AstNode, state: MutableTestBindings): void {
  const id = getNodeProp(node, "id");
  const initRaw = getNodeProp(node, "init");
  const localName = id?.type === "Identifier" ? getStringProp(id, "name") : null;
  if (localName === null || initRaw === null) {
    return;
  }
  const init = unwrapExpr(initRaw);
  const strVal = staticStringValue(init);
  if (strVal !== null) {
    state.stringConsts.set(localName, strVal);
    return;
  }
  if (init.type === "ArrayExpression" && getNodeArrayProp(init, "elements").length === 0) {
    state.emptyArrays.add(localName);
    return;
  }
  const optFlag = findBannedOptionInObject(init);
  if (optFlag !== null) {
    state.bannedOptionVars.set(localName, optFlag);
    return;
  }
  recordRunnerAliasInit(localName, init, state);
}

/**
 * Collect Vitest/node:test runners, namespaces, local aliases, empty tables, and string constants.
 */
export function collectTestFileBindings(program: AstNode): TestFileBindings {
  const state: MutableTestBindings = {
    runners: new Set(["test", "it", "describe", "suite"]),
    vitestNamespaces: new Set<string>(),
    bannedCalleeAliases: new Map<string, string>(),
    stringConsts: new Map<string, string>(),
    emptyArrays: new Set<string>(),
    bannedOptionVars: new Map<string, string>(),
  };
  recordVitestImports(program, state);
  walkAst(program, (node) => {
    if (node.type === "VariableDeclarator") {
      inspectTestDeclarator(node, state);
    }
  });
  return state;
}

function splitIdentifierTokens(raw: string): readonly string[] {
  return raw
    .replace(/([a-z])([A-Z])/g, "$1_$2")
    .toLowerCase()
    .split(/[^a-z0-9]+/)
    .filter((tok) => tok.length > 0);
}

function stripRelativePathPrefix(raw: string): string {
  return raw
    .replace(/^(?:\.\.?\/)+/, "")
    .replace(/^\/+/, "")
    .toLowerCase();
}

function matchesSourceRootPath(rawPath: string, sourceRoots: readonly string[]): boolean {
  const stripped = stripRelativePathPrefix(rawPath.replaceAll("\\", "/"));
  if (NON_SOURCE_DATA_EXT_RE.test(stripped)) {
    return false;
  }
  return sourceRoots.some((srcRoot) => {
    const cleanRoot = srcRoot.toLowerCase().replace(/^\/+|\/+$/g, "");
    return stripped === cleanRoot || stripped.startsWith(`${cleanRoot}/`);
  });
}

/**
 * Determine whether a filesystem read argument targets production `source_roots` (not a temp fixture).
 */
export function looksLikeSourceScrapeArg(
  arg: AstNode | null,
  config: SlopGuardConfig,
  stringConsts: ReadonlyMap<string, string>,
): boolean {
  if (arg === null) {
    return false;
  }
  let hasTempHint = false;
  let referencesSrc = false;
  walkAst(arg, (node) => {
    if (node.type === "Identifier") {
      const name = getStringProp(node, "name") ?? "";
      if (splitIdentifierTokens(name).some((tok) => TEMP_TOKENS.has(tok))) {
        hasTempHint = true;
      }
      const constVal = stringConsts.get(name);
      if (constVal !== undefined && matchesSourceRootPath(constVal, config.sourceRoots)) {
        referencesSrc = true;
      }
      return;
    }
    const lit = staticStringValue(node);
    if (lit !== null) {
      if (matchesSourceRootPath(lit, config.sourceRoots)) {
        referencesSrc = true;
      } else if (splitIdentifierTokens(lit).some((tok) => TEMP_TOKENS.has(tok))) {
        hasTempHint = true;
      }
    }
  });
  return referencesSrc && !hasTempHint;
}
