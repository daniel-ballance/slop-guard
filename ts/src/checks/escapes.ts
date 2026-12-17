/**
 * TypeScript escape-hatch bans outside canonical `shim_paths` and `bootstrap_paths`.
 */

import { isUnderAny, type SlopGuardConfig } from "../config.ts";
import { createFinding, type Finding } from "../findings.ts";
import {
  getBoolProp,
  getNodeArrayProp,
  getNodeProp,
  getStringProp,
  offsetToLine,
  staticStringValue,
  walkAst,
  type AstNode,
  type ParsedSource,
} from "../syntax.ts";
import { collectEscapeAliases, unwrapTypeParens } from "./escapes-aliases.ts";
import { checkCallAndNewNode, checkGlobalWriteOrTemplateNode } from "./escapes-runtime.ts";

const UNSAFE_INTERMEDIATE_TYPES = new Set([
  "TSUnknownKeyword",
  "TSAnyKeyword",
  "TSNeverKeyword",
  "TSObjectKeyword",
]);

function isDoubleCast(node: AstNode): boolean {
  if (node.type !== "TSAsExpression" && node.type !== "TSTypeAssertion") {
    return false;
  }
  let inner = getNodeProp(node, "expression");
  while (
    inner !== null &&
    (inner.type === "ParenthesizedExpression" || inner.type === "TSSatisfiesExpression")
  ) {
    inner = getNodeProp(inner, "expression");
  }
  if (inner === null || (inner.type !== "TSAsExpression" && inner.type !== "TSTypeAssertion")) {
    return false;
  }
  const innerType = unwrapTypeParens(getNodeProp(inner, "typeAnnotation"));
  return innerType !== null && UNSAFE_INTERMEDIATE_TYPES.has(innerType.type);
}

function checkTypeEscapeNode(node: AstNode, parsed: ParsedSource, line: number): Finding | null {
  if (node.type === "TSAnyKeyword") {
    return createFinding({
      rule: "no-any-outside-shims",
      path: parsed.relPath,
      line,
      fingerprint: "any",
      message: "Explicit `any` is banned outside canonical `shim_paths`.",
    });
  }
  if (isDoubleCast(node)) {
    return createFinding({
      rule: "no-unsafe-cast-outside-shims",
      path: parsed.relPath,
      line,
      fingerprint: "double-cast",
      message: "Double cast (`as unknown/any/never/object as T`) is banned outside shims.",
    });
  }
  const isDefinite =
    (node.type === "VariableDeclarator" || node.type === "PropertyDefinition") &&
    getBoolProp(node, "definite");
  if (node.type === "TSNonNullExpression" || isDefinite) {
    return createFinding({
      rule: "no-non-null-assertion-outside-shims",
      path: parsed.relPath,
      line,
      fingerprint: node.type,
      message: "Non-null (`!`) or definite-assignment (`!:`) assertion is banned outside shims.",
    });
  }
  return null;
}

function isUniqueSymbolDeclarator(decl: AstNode): boolean {
  const id = getNodeProp(decl, "id");
  const typeAnn = id !== null ? getNodeProp(id, "typeAnnotation") : null;
  const inner = typeAnn !== null ? getNodeProp(typeAnn, "typeAnnotation") : null;
  if (inner?.type !== "TSTypeOperator" || getStringProp(inner, "operator") !== "unique") {
    return false;
  }
  const target = getNodeProp(inner, "typeAnnotation");
  return target?.type === "TSSymbolKeyword";
}

function isBrandedUniqueSymbolDecl(node: AstNode): boolean {
  if (
    node.type !== "VariableDeclaration" ||
    !getBoolProp(node, "declare") ||
    getStringProp(node, "kind") !== "const"
  ) {
    return false;
  }
  const decls = getNodeArrayProp(node, "declarations");
  return decls.length > 0 && decls.every((decl) => isUniqueSymbolDeclarator(decl));
}

function checkAmbientNode(
  node: AstNode,
  parsed: ParsedSource,
  inAllowedAmbient: boolean,
  line: number,
): Finding | null {
  if (inAllowedAmbient || isBrandedUniqueSymbolDecl(node)) {
    return null;
  }
  const isAmbientDecl =
    (node.type === "TSModuleDeclaration" && getBoolProp(node, "declare")) ||
    (node.type === "TSDeclareFunction" && getBoolProp(node, "declare")) ||
    ((node.type === "VariableDeclaration" || node.type === "ClassDeclaration") &&
      getBoolProp(node, "declare"));
  if (!isAmbientDecl) {
    return null;
  }
  return createFinding({
    rule: "no-ambient-escape-outside-shims",
    path: parsed.relPath,
    line,
    fingerprint: node.type,
    message: "Ambient `declare` escape is banned outside `shim_paths` and `allowed_ambient_paths`.",
  });
}

function checkDynamicImportNode(
  node: AstNode,
  parsed: ParsedSource,
  config: SlopGuardConfig,
  line: number,
): Finding | null {
  if (isUnderAny(parsed.relPath, config.bootstrapPaths)) {
    return null;
  }
  const literalSpec = staticStringValue(getNodeProp(node, "source"));
  const isAllowedReactLazy =
    config.react &&
    isUnderAny(parsed.relPath, config.uiPaths) &&
    literalSpec !== null &&
    literalSpec.startsWith(".");
  return isAllowedReactLazy
    ? null
    : createFinding({
        rule: "no-dynamic-import",
        path: parsed.relPath,
        line,
        fingerprint: literalSpec ?? "<computed>",
        message:
          "Dynamic `import()` is banned outside `bootstrap_paths` (or literal relative UI code-splitting).",
      });
}

function checkVmImportNode(node: AstNode, parsed: ParsedSource, line: number): Finding | null {
  let vmSpec: string | null = null;
  if (
    node.type === "ImportDeclaration" ||
    node.type === "ExportNamedDeclaration" ||
    node.type === "ExportAllDeclaration"
  ) {
    vmSpec = staticStringValue(getNodeProp(node, "source"));
  } else if (node.type === "TSImportEqualsDeclaration") {
    const ref = getNodeProp(node, "moduleReference");
    vmSpec =
      ref?.type === "TSExternalModuleReference"
        ? staticStringValue(getNodeProp(ref, "expression"))
        : null;
  }
  return vmSpec === "vm" || vmSpec === "node:vm"
    ? createFinding({
        rule: "no-dynamic-eval-outside-shims",
        path: parsed.relPath,
        line,
        symbol: vmSpec,
        message: `Importing or re-exporting '${vmSpec}' is banned outside canonical shims.`,
      })
    : null;
}

function checkDynamicOrVmImportNode(
  node: AstNode,
  parsed: ParsedSource,
  config: SlopGuardConfig,
  line: number,
): Finding | null {
  return node.type === "ImportExpression"
    ? checkDynamicImportNode(node, parsed, config, line)
    : checkVmImportNode(node, parsed, line);
}

/**
 * Check a parsed TypeScript source file for type, cast, assertion, eval, global mutation, and ambient escapes.
 */
export function checkEscapes(parsed: ParsedSource, config: SlopGuardConfig): readonly Finding[] {
  const inShim = isUnderAny(parsed.relPath, config.shimPaths);
  const inAllowedAmbient = isUnderAny(parsed.relPath, config.allowedAmbientPaths);
  const findings: Finding[] = [];

  if (/\.d\.[cm]?ts$/i.test(parsed.relPath) && !inShim && !inAllowedAmbient) {
    findings.push(
      createFinding({
        rule: "no-ambient-escape-outside-shims",
        path: parsed.relPath,
        line: 1,
        message:
          "Ambient `.d.ts`/`.d.mts`/`.d.cts` file is banned outside `shim_paths` and `allowed_ambient_paths`.",
      }),
    );
  }
  if (inShim) {
    return findings;
  }

  const aliases = collectEscapeAliases(parsed.program);
  walkAst(parsed.program, (node) => {
    const line = offsetToLine(parsed.lineStarts, node.start ?? 0);
    const finding =
      checkTypeEscapeNode(node, parsed, line) ??
      (node.type === "CallExpression" || node.type === "NewExpression"
        ? checkCallAndNewNode(node, parsed, aliases)
        : null) ??
      checkAmbientNode(node, parsed, inAllowedAmbient, line) ??
      checkGlobalWriteOrTemplateNode(node, parsed, aliases, line) ??
      checkDynamicOrVmImportNode(node, parsed, config, line);
    if (finding !== null) {
      findings.push(finding);
    }
  });
  return findings;
}

/**
 * Flag ALL untyped JavaScript files discovered inside TypeScript source roots (including shims).
 */
export function checkUntypedJsInSrc(
  sourceJsFiles: readonly string[],
  _config: SlopGuardConfig,
): readonly Finding[] {
  return sourceJsFiles.map((relPath) =>
    createFinding({
      rule: "no-untyped-js-in-src",
      path: relPath,
      line: 1,
      message: `Untyped JavaScript file '${relPath}' inside TypeScript source root.`,
    }),
  );
}
