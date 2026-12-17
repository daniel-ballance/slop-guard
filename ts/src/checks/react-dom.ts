/**
 * React array-index key checks and raw HTML DOM sink checks for `checkReactGuardrails`.
 */

import { createFinding, type Finding } from "../findings.ts";
import {
  getNodeArrayProp,
  getNodeProp,
  getStringProp,
  offsetToLine,
  staticMemberName,
  staticStringValue,
  unwrapExpr,
  walkAst,
  type AstNode,
  type ParsedSource,
} from "../syntax.ts";

const RAW_DOM_SINKS = new Set(["innerHTML", "outerHTML"]);
const RAW_DOM_CALL_SINKS = new Set([
  "insertAdjacentHTML",
  "setHTMLUnsafe",
  "createContextualFragment",
]);
const DOCUMENT_WRITE_METHODS = new Set(["write", "writeln"]);

function findArrayCallbackArg(node: AstNode): AstNode | null {
  const callee = getNodeProp(node, "callee");
  if (callee === null) {
    return null;
  }
  const innerCallee = unwrapExpr(callee);
  const method = staticMemberName(innerCallee);
  const args = getNodeArrayProp(node, "arguments");
  if (method === "map" || method === "flatMap") {
    return args[0] ?? null;
  }
  if (method === "from") {
    const obj = getNodeProp(innerCallee, "object");
    if (obj?.type === "Identifier" && getStringProp(obj, "name") === "Array") {
      return args[1] ?? null;
    }
  }
  return null;
}

function extractCallbackIndexInfo(
  node: AstNode,
): { readonly indexName: string; readonly body: AstNode } | null {
  const callback = findArrayCallbackArg(node);
  if (
    callback === null ||
    (callback.type !== "ArrowFunctionExpression" && callback.type !== "FunctionExpression")
  ) {
    return null;
  }
  const rawParam = getNodeArrayProp(callback, "params")[1];
  const paramId =
    rawParam?.type === "AssignmentPattern" ? getNodeProp(rawParam, "left") : (rawParam ?? null);
  const indexName = paramId?.type === "Identifier" ? getStringProp(paramId, "name") : null;
  const body = getNodeProp(callback, "body");
  return indexName !== null && body !== null ? { indexName, body } : null;
}

function collectIndexAliases(body: AstNode, indexName: string): ReadonlySet<string> {
  const tracked = new Set([indexName]);
  walkAst(body, (child) => {
    if (child.type !== "VariableDeclarator") {
      return;
    }
    const id = getNodeProp(child, "id");
    const init = getNodeProp(child, "init");
    const initUnwrapped = init !== null ? unwrapExpr(init) : null;
    if (
      id?.type === "Identifier" &&
      initUnwrapped?.type === "Identifier" &&
      tracked.has(getStringProp(initUnwrapped, "name") ?? "")
    ) {
      const alias = getStringProp(id, "name");
      if (alias !== null) {
        tracked.add(alias);
      }
    }
  });
  return tracked;
}

function isNameShadowedInParents(parents: readonly AstNode[], names: ReadonlySet<string>): boolean {
  for (const anc of parents) {
    if (
      anc.type !== "ArrowFunctionExpression" &&
      anc.type !== "FunctionExpression" &&
      anc.type !== "FunctionDeclaration"
    ) {
      continue;
    }
    for (const p of getNodeArrayProp(anc, "params")) {
      const target = p.type === "AssignmentPattern" ? getNodeProp(p, "left") : p;
      const pName = target?.type === "Identifier" ? getStringProp(target, "name") : null;
      if (pName !== null && names.has(pName)) {
        return true;
      }
    }
  }
  return false;
}

function expressionReferencesAny(node: AstNode, targets: ReadonlySet<string>): boolean {
  let found = false;
  walkAst(node, (child, parents) => {
    if (found || child.type !== "Identifier") {
      return;
    }
    const name = getStringProp(child, "name");
    if (name === null || !targets.has(name)) {
      return;
    }
    const parent = parents[parents.length - 1] ?? null;
    if (
      parent?.type === "MemberExpression" &&
      getNodeProp(parent, "property") === child &&
      parent["computed"] !== true
    ) {
      return;
    }
    found = true;
  });
  return found;
}

function extractKeyPropExpression(inner: AstNode): AstNode | null {
  if (inner.type === "JSXAttribute") {
    const attrName = getNodeProp(inner, "name");
    if (attrName?.type === "JSXIdentifier" && getStringProp(attrName, "name") === "key") {
      const attrVal = getNodeProp(inner, "value");
      return attrVal?.type === "JSXExpressionContainer" ? getNodeProp(attrVal, "expression") : null;
    }
    return null;
  }
  if (inner.type === "Property") {
    const propKey = getNodeProp(inner, "key");
    const propName =
      propKey !== null ? (getStringProp(propKey, "name") ?? staticStringValue(propKey)) : null;
    return propName === "key" ? getNodeProp(inner, "value") : null;
  }
  return null;
}

/**
 * Inspect `.map()`, `.flatMap()`, and `Array.from()` callbacks for array-index React `key` usage.
 */
export function checkCallbackArrayIndexKeys(
  node: AstNode,
  parsed: ParsedSource,
  findings: Finding[],
): void {
  const info = extractCallbackIndexInfo(node);
  if (info === null) {
    return;
  }
  const tracked = collectIndexAliases(info.body, info.indexName);
  walkAst(info.body, (inner, parents) => {
    if (isNameShadowedInParents(parents, tracked)) {
      return;
    }
    const keyExpr = extractKeyPropExpression(inner);
    if (keyExpr !== null && expressionReferencesAny(keyExpr, tracked)) {
      findings.push(
        createFinding({
          rule: "no-array-index-key",
          path: parsed.relPath,
          line: offsetToLine(parsed.lineStarts, inner.start ?? 0),
          symbol: info.indexName,
          message: `React \`key\` references array index '${info.indexName}'. Use a stable domain ID.`,
        }),
      );
    }
  });
}

function hasRawDomSinkKey(arg: AstNode): boolean {
  const unwrapped = unwrapExpr(arg);
  if (unwrapped.type !== "ObjectExpression") {
    return false;
  }
  return getNodeArrayProp(unwrapped, "properties").some((p) => {
    const k = getNodeProp(p, "key");
    const kName = k !== null ? (getStringProp(k, "name") ?? staticStringValue(k)) : null;
    return kName !== null && RAW_DOM_SINKS.has(kName);
  });
}

/**
 * Inspect CallExpression nodes for raw HTML DOM sinks (`insertAdjacentHTML`, `setHTMLUnsafe`, `document.write`, `Object.assign`).
 */
export function checkUnsafeHtmlCall(
  node: AstNode,
  innerCallee: AstNode,
  relPath: string,
  line: number,
): Finding | null {
  if (innerCallee.type !== "MemberExpression") {
    return null;
  }
  const method = staticMemberName(innerCallee);
  if (method !== null && RAW_DOM_CALL_SINKS.has(method)) {
    return createFinding({
      rule: "no-dangerously-set-inner-html",
      path: relPath,
      line,
      symbol: method,
      message: `Raw HTML sink \`${method}()\` is banned outside \`sanitizer_paths\`.`,
    });
  }
  const obj = getNodeProp(innerCallee, "object");
  const objName = obj?.type === "Identifier" ? getStringProp(obj, "name") : null;
  if (objName === "document" && method !== null && DOCUMENT_WRITE_METHODS.has(method)) {
    return createFinding({
      rule: "no-dangerously-set-inner-html",
      path: relPath,
      line,
      symbol: `document.${method}`,
      message: `\`document.${method}()\` raw HTML sink is banned outside \`sanitizer_paths\`.`,
    });
  }
  if (objName === "Object" && method === "assign") {
    const hasSink = getNodeArrayProp(node, "arguments")
      .slice(1)
      .some((arg) => hasRawDomSinkKey(arg));
    if (hasSink) {
      return createFinding({
        rule: "no-dangerously-set-inner-html",
        path: relPath,
        line,
        symbol: "Object.assign(innerHTML)",
        message:
          "Assigning `innerHTML`/`outerHTML` via Object.assign is banned outside `sanitizer_paths`.",
      });
    }
  }
  return null;
}

/**
 * Inspect Property and AssignmentExpression nodes for `dangerouslySetInnerHTML` and `.innerHTML` writes.
 */
export function checkRawHtmlPropertyOrAssign(
  node: AstNode,
  relPath: string,
  line: number,
): Finding | null {
  if (node.type === "Property") {
    const key = getNodeProp(node, "key");
    const keyName = key !== null ? (getStringProp(key, "name") ?? staticStringValue(key)) : null;
    if (keyName === "dangerouslySetInnerHTML") {
      return createFinding({
        rule: "no-dangerously-set-inner-html",
        path: relPath,
        line,
        symbol: "dangerouslySetInnerHTML",
        message:
          "Constructing `dangerouslySetInnerHTML` props is banned outside `sanitizer_paths`.",
      });
    }
    return null;
  }
  if (node.type !== "AssignmentExpression") {
    return null;
  }
  const leftRaw = getNodeProp(node, "left");
  const left = leftRaw !== null ? unwrapExpr(leftRaw) : null;
  const propName = left?.type === "MemberExpression" ? staticMemberName(left) : null;
  if (propName !== null && RAW_DOM_SINKS.has(propName)) {
    return createFinding({
      rule: "no-dangerously-set-inner-html",
      path: relPath,
      line,
      symbol: propName,
      message: `Assigning \`.${propName}\` raw HTML sink is banned outside \`sanitizer_paths\`.`,
    });
  }
  return null;
}
