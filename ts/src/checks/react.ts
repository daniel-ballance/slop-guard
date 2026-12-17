/**
 * Optional React guardrails (`react = true`): effect bans, hooks cap, raw HTML sinks, index keys, manual memo.
 */

import { isUnderAny, type SlopGuardConfig } from "../config.ts";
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
import {
  BANNED_EFFECT_HOOKS,
  collectReactBindings,
  isReactCoreSpecifier,
  MANUAL_MEMO_HOOKS,
  resolveReactCallee,
  type ReactBindings,
} from "./react-bindings.ts";
import {
  checkCallbackArrayIndexKeys,
  checkRawHtmlPropertyOrAssign,
  checkUnsafeHtmlCall,
} from "./react-dom.ts";

interface ReactFileScope {
  readonly parsed: ParsedSource;
  readonly config: SlopGuardConfig;
  readonly bindings: ReactBindings;
  readonly inHooks: boolean;
  readonly inSanitizer: boolean;
}

function checkResolvedReactHook(
  callee: AstNode,
  parents: readonly AstNode[],
  scope: ReactFileScope,
  line: number,
): Finding | null {
  const resolved = resolveReactCallee(callee, parents, scope.bindings);
  if (resolved === null || resolved.kind === "createElement" || scope.inHooks) {
    return null;
  }
  if (resolved.kind === "effect") {
    return createFinding({
      rule: "no-raw-use-effect",
      path: scope.parsed.relPath,
      line,
      symbol: resolved.hook,
      message: `Direct \`${resolved.hook}()\` is banned outside \`hooks_paths\` and \`shim_paths\`.`,
    });
  }
  if (resolved.kind === "memo" && scope.config.reactCompiler) {
    return createFinding({
      rule: "no-manual-memo-with-compiler",
      path: scope.parsed.relPath,
      line,
      symbol: resolved.hook,
      message: `Manual \`${resolved.hook}\` is redundant when React Compiler is enabled.`,
    });
  }
  return null;
}

function checkReactCall(
  node: AstNode,
  parents: readonly AstNode[],
  scope: ReactFileScope,
  findings: Finding[],
): void {
  const callee = getNodeProp(node, "callee");
  if (callee === null) {
    return;
  }
  const line = offsetToLine(scope.parsed.lineStarts, node.start ?? 0);
  const hookFinding = checkResolvedReactHook(callee, parents, scope, line);
  if (hookFinding !== null) {
    findings.push(hookFinding);
  }
  if (!scope.inSanitizer) {
    const htmlFinding = checkUnsafeHtmlCall(node, unwrapExpr(callee), scope.parsed.relPath, line);
    if (htmlFinding !== null) {
      findings.push(htmlFinding);
    }
  }
  checkCallbackArrayIndexKeys(node, scope.parsed, findings);
}

function containsMathRandomCall(expr: AstNode): boolean {
  let hasRandom = false;
  walkAst(expr, (child) => {
    if (child.type === "MemberExpression" && staticMemberName(child) === "random") {
      const obj = getNodeProp(child, "object");
      if (obj?.type === "Identifier" && getStringProp(obj, "name") === "Math") {
        hasRandom = true;
      }
    }
  });
  return hasRandom;
}

function checkJsxAttributeNode(node: AstNode, scope: ReactFileScope, line: number): Finding | null {
  const attrName = getNodeProp(node, "name");
  const name = attrName?.type === "JSXIdentifier" ? getStringProp(attrName, "name") : null;
  if (!scope.inSanitizer && (name === "dangerouslySetInnerHTML" || name === "srcDoc")) {
    return createFinding({
      rule: "no-dangerously-set-inner-html",
      path: scope.parsed.relPath,
      line,
      symbol: name,
      message: `\`${name}\` raw HTML prop is banned outside \`sanitizer_paths\` and \`shim_paths\`.`,
    });
  }
  if (name === "key") {
    const val = getNodeProp(node, "value");
    const expr = val?.type === "JSXExpressionContainer" ? getNodeProp(val, "expression") : null;
    if (expr !== null && containsMathRandomCall(expr)) {
      return createFinding({
        rule: "no-array-index-key",
        path: scope.parsed.relPath,
        line,
        symbol: "Math.random()",
        message: "Non-deterministic `key={Math.random()}` remounts components on every render.",
      });
    }
  }
  return null;
}

function checkReactExportSpecifier(
  spec: AstNode,
  scope: ReactFileScope,
  line: number,
): Finding | null {
  const local = getNodeProp(spec, "local");
  const name = local !== null ? getStringProp(local, "name") : null;
  if (name === null) {
    return null;
  }
  if (BANNED_EFFECT_HOOKS.has(name)) {
    return createFinding({
      rule: "no-raw-use-effect",
      path: scope.parsed.relPath,
      line,
      symbol: `re-export:${name}`,
      message: `Re-exporting raw \`${name}\` from React is banned outside \`shim_paths\`.`,
    });
  }
  if (scope.config.reactCompiler && MANUAL_MEMO_HOOKS.has(name)) {
    return createFinding({
      rule: "no-manual-memo-with-compiler",
      path: scope.parsed.relPath,
      line,
      symbol: `re-export:${name}`,
      message: `Re-exporting manual \`${name}\` from React is banned when React Compiler is enabled.`,
    });
  }
  return null;
}

function checkReactReexportsAndDirectives(
  node: AstNode,
  scope: ReactFileScope,
  line: number,
): Finding | null {
  if (node.type === "ExpressionStatement" && scope.config.reactCompiler) {
    if (staticStringValue(getNodeProp(node, "expression")) === "use no memo") {
      return createFinding({
        rule: "no-manual-memo-with-compiler",
        path: scope.parsed.relPath,
        line,
        symbol: "use no memo",
        message: '`"use no memo"` opt-out directive is banned when React Compiler is enabled.',
      });
    }
  }
  if (
    node.type === "ExportNamedDeclaration" &&
    isReactCoreSpecifier(staticStringValue(getNodeProp(node, "source")))
  ) {
    for (const spec of getNodeArrayProp(node, "specifiers")) {
      const hit = checkReactExportSpecifier(spec, scope, line);
      if (hit !== null) {
        return hit;
      }
    }
  }
  return null;
}

function checkReactFile(parsed: ParsedSource, config: SlopGuardConfig): readonly Finding[] {
  if (isUnderAny(parsed.relPath, config.shimPaths)) {
    return [];
  }
  const scope: ReactFileScope = {
    parsed,
    config,
    bindings: collectReactBindings(parsed.program),
    inHooks: isUnderAny(parsed.relPath, config.hooksPaths),
    inSanitizer: isUnderAny(parsed.relPath, config.sanitizerPaths),
  };
  const findings: Finding[] = [];
  walkAst(parsed.program, (node, parents) => {
    if (node.type === "CallExpression") {
      checkReactCall(node, parents, scope, findings);
      return;
    }
    const line = offsetToLine(parsed.lineStarts, node.start ?? 0);
    const found =
      checkReactReexportsAndDirectives(node, scope, line) ??
      (node.type === "JSXAttribute" ? checkJsxAttributeNode(node, scope, line) : null) ??
      (!scope.inSanitizer ? checkRawHtmlPropertyOrAssign(node, parsed.relPath, line) : null);
    if (found !== null) {
      findings.push(found);
    }
  });
  return findings;
}

/**
 * Run all optional React guardrails across parsed source files when `config.react` is true.
 */
export function checkReactGuardrails(
  parsedFiles: readonly ParsedSource[],
  config: SlopGuardConfig,
): readonly Finding[] {
  if (!config.react) {
    return [];
  }
  const findings: Finding[] = [];
  let hooksFileCount = 0;
  for (const parsed of parsedFiles) {
    if (isUnderAny(parsed.relPath, config.hooksPaths)) {
      hooksFileCount += 1;
    }
    findings.push(...checkReactFile(parsed, config));
  }
  if (config.hooksPaths.length > 0 && hooksFileCount > config.maxHooksFiles) {
    findings.push(
      createFinding({
        rule: "hooks-budget-exceeded",
        path: config.hooksPaths[0] ?? "src/hooks",
        line: 1,
        symbol: "hooks_budget",
        metricValue: hooksFileCount,
        message: `Found ${String(hooksFileCount)} files under \`hooks_paths\` (limit ${String(config.maxHooksFiles)}).`,
      }),
    );
  }
  return findings;
}
