/**
 * Runtime test-context skip and tagged-template `.each` helpers for `checkTestIntegrity`.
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
import { collectMemberChainWithConsts, type TestFileBindings } from "./test-integrity-bindings.ts";

function collectContextSkipNames(firstParam: AstNode): {
  readonly ctxNames: ReadonlySet<string>;
  readonly directSkipNames: ReadonlySet<string>;
} {
  const ctxNames = new Set<string>();
  const directSkipNames = new Set<string>();
  if (firstParam.type === "Identifier") {
    const name = getStringProp(firstParam, "name");
    if (name !== null) {
      ctxNames.add(name);
    }
    return { ctxNames, directSkipNames };
  }
  if (firstParam.type !== "ObjectPattern") {
    return { ctxNames, directSkipNames };
  }
  for (const prop of getNodeArrayProp(firstParam, "properties")) {
    const key = getNodeProp(prop, "key");
    const val = getNodeProp(prop, "value");
    const keyName = key !== null ? (getStringProp(key, "name") ?? staticStringValue(key)) : null;
    const valName = val?.type === "Identifier" ? getStringProp(val, "name") : null;
    if (keyName === "skip" && valName !== null) {
      directSkipNames.add(valName);
    }
  }
  return { ctxNames, directSkipNames };
}

function checkMemberContextSkip(
  unwrapped: AstNode,
  parsed: ParsedSource,
  ctxNames: ReadonlySet<string>,
  line: number,
): Finding | null {
  if (unwrapped.type !== "MemberExpression" || staticMemberName(unwrapped) !== "skip") {
    return null;
  }
  const obj = getNodeProp(unwrapped, "object");
  const objName = obj?.type === "Identifier" ? getStringProp(obj, "name") : null;
  if (objName === null || !ctxNames.has(objName)) {
    return null;
  }
  return createFinding({
    rule: "no-unapproved-test-skip",
    path: parsed.relPath,
    line,
    symbol: `${objName}.skip()`,
    message: `Runtime context skip \`${objName}.skip()\` silences tests dynamically.`,
  });
}

function classifyContextSkipCall(
  inner: AstNode,
  parsed: ParsedSource,
  ctxNames: ReadonlySet<string>,
  directSkipNames: ReadonlySet<string>,
): Finding | null {
  const callee = getNodeProp(inner, "callee");
  const unwrapped = callee !== null ? unwrapExpr(callee) : null;
  if (unwrapped === null) {
    return null;
  }
  const line = offsetToLine(parsed.lineStarts, inner.start ?? 0);
  if (
    unwrapped.type === "Identifier" &&
    directSkipNames.has(getStringProp(unwrapped, "name") ?? "")
  ) {
    return createFinding({
      rule: "no-unapproved-test-skip",
      path: parsed.relPath,
      line,
      symbol: "context.skip()",
      message: "Destructured runtime `skip()` silences tests dynamically.",
    });
  }
  return checkMemberContextSkip(unwrapped, parsed, ctxNames, line);
}

/**
 * Flag runtime `ctx.skip()` or destructured `({ skip }) => skip()` inside test callbacks.
 */
export function checkCallbackContextSkip(
  callbackNode: AstNode | undefined,
  parsed: ParsedSource,
  findings: Finding[],
): void {
  if (
    callbackNode === undefined ||
    (callbackNode.type !== "ArrowFunctionExpression" && callbackNode.type !== "FunctionExpression")
  ) {
    return;
  }
  const firstParam = getNodeArrayProp(callbackNode, "params")[0];
  const body = getNodeProp(callbackNode, "body");
  if (firstParam === undefined || body === null) {
    return;
  }
  const { ctxNames, directSkipNames } = collectContextSkipNames(firstParam);
  if (ctxNames.size === 0 && directSkipNames.size === 0) {
    return;
  }
  walkAst(body, (inner) => {
    if (inner.type !== "CallExpression") {
      return;
    }
    const found = classifyContextSkipCall(inner, parsed, ctxNames, directSkipNames);
    if (found !== null) {
      findings.push(found);
    }
  });
}

/**
 * Return true if a member chain starts from a test runner or `vitestNamespace.runner`.
 */
export function isRunnerOrNamespaceChain(
  rootName: string | null,
  props: readonly string[],
  bindings: TestFileBindings,
): boolean {
  if (rootName === null) {
    return false;
  }
  if (bindings.runners.has(rootName)) {
    return true;
  }
  return (
    bindings.vitestNamespaces.has(rootName) &&
    props[0] !== undefined &&
    bindings.runners.has(props[0])
  );
}

/**
 * Flag header-only tagged-template `it.each\`a | b\`(...)` with zero data rows.
 */
export function checkTaggedEachTemplate(
  node: AstNode,
  parsed: ParsedSource,
  bindings: TestFileBindings,
  findings: Finding[],
): void {
  const tag = getNodeProp(node, "tag");
  if (tag === null) {
    return;
  }
  const chain = collectMemberChainWithConsts(tag, bindings.stringConsts);
  const lastProp = chain.props[chain.props.length - 1] ?? "";
  if (
    (lastProp !== "each" && lastProp !== "for") ||
    !isRunnerOrNamespaceChain(chain.root, chain.props, bindings)
  ) {
    return;
  }
  const quasi = getNodeProp(node, "quasi");
  const quasis = quasi !== null ? getNodeArrayProp(quasi, "quasis") : [];
  const combined = quasis
    .map((q) => {
      const val = q["value"];
      return typeof val === "object" &&
        val !== null &&
        "raw" in val &&
        typeof val["raw"] === "string"
        ? val["raw"]
        : "";
    })
    .join("");
  const nonEmptyLines = combined
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter((l) => l.length > 0);
  if (nonEmptyLines.length <= 1) {
    findings.push(
      createFinding({
        rule: "no-unapproved-test-skip",
        path: parsed.relPath,
        line: offsetToLine(parsed.lineStarts, node.start ?? 0),
        symbol: `${chain.root ?? "test"}.${lastProp}\`...\``,
        message: "Tagged template `.each` contains no data rows (header only).",
      }),
    );
  }
}
