/**
 * Strict comment ban: zero line comments, non-JSDoc block comments, body-level JSDoc, pseudo-comments, or suppressions.
 * Checked JavaScript has no type syntax, so type-only JSDoc is allowed inside its bodies.
 */

import { checkDirective, checkedJs } from "./checked-js.ts";
import { isUnderAny, type SlopGuardConfig } from "../config.ts";
import { createFinding, type Finding } from "../findings.ts";
import {
  collectDeclarationStarts,
  getNodeProp,
  getStringProp,
  offsetToLine,
  unwrapParens,
  walkAst,
  type AstNode,
  type ParsedSource,
  type RawComment,
} from "../syntax.ts";

const SUPPRESSION_DIRECTIVE_RE =
  /(?:@ts-(?:ignore|expect-error|nocheck)|(?:oxlint|eslint)-disable(?:-[a-z-]+)?|biome-ignore|(?:istanbul|v8|c8)\s+ignore|Stryker\s+disable|@lintignore\b)/i;

const TRIPLE_SLASH_TYPES_RE = /^\/\s*<reference\s+types=["'][^"']+["']\s*\/>$/i;

const ALLOWED_DIRECTIVE_LITERALS = new Set([
  "use strict",
  "use client",
  "use server",
  "use memo",
  "use no memo",
]);

function isValidJsDocBlock(comment: RawComment): boolean {
  return (
    comment.type === "Block" &&
    /^\*(?!\*)/.test(comment.value) &&
    comment.value.slice(1).trim().length > 0
  );
}

function isInsideJsxBraces(parsed: ParsedSource, comment: RawComment): boolean {
  if (!parsed.relPath.endsWith(".tsx") && !parsed.relPath.endsWith(".jsx")) {
    return false;
  }
  const { text } = parsed;
  let left = comment.start - 1;
  while (left >= 0 && /\s/.test(text[left] ?? "")) {
    left -= 1;
  }
  let right = comment.end;
  while (right < text.length && /\s/.test(text[right] ?? "")) {
    right += 1;
  }
  return text[left] === "{" && text[right] === "}";
}

function isAllowedMagicComment(
  comment: RawComment,
  parsed: ParsedSource,
  config: SlopGuardConfig,
): boolean {
  if (comment.type === "Block") {
    return config.allowedMagicComments.includes(comment.value.trim());
  }
  if (comment.value.trim() === "@ts-check" && checkDirective(parsed, comment.start)) return true;
  return (
    TRIPLE_SLASH_TYPES_RE.test(comment.value.trim()) &&
    isUnderAny(parsed.relPath, config.allowedAmbientPaths)
  );
}

const TYPE_TAG_LINE_RE =
  /^@(?:type|satisfies|returns?|this|param|template)\s*(?:\{.*\})?\s*[\w$.[\]]*$/;

function isTypeOnlyJsDoc(comment: RawComment): boolean {
  if (!isValidJsDocBlock(comment)) {
    return false;
  }
  const lines = comment.value
    .split("\n")
    .map((line) => line.replace(/^\s*\*?\s*/, "").trim())
    .filter((line) => line.length > 0);
  return lines.every((line) => TYPE_TAG_LINE_RE.test(line));
}

function isModuleLeadingJsDoc(text: string, comment: RawComment): boolean {
  const prefix = text.slice(0, comment.start).replace(/^#![^\r\n]*\r?\n?/, "");
  return prefix.trim().length === 0;
}

function isDeclarationAttachedJsDoc(
  parsed: ParsedSource,
  comment: RawComment,
  declarationStarts: ReadonlySet<number>,
): boolean {
  if (!isValidJsDocBlock(comment) || isInsideJsxBraces(parsed, comment)) {
    return false;
  }
  if (isModuleLeadingJsDoc(parsed.text, comment)) {
    return true;
  }
  let idx = comment.end;
  while (idx < parsed.text.length && /\s/.test(parsed.text[idx] ?? "")) {
    idx += 1;
  }
  return declarationStarts.has(idx);
}

function classifyDisallowedComment(
  comment: RawComment,
  parsed: ParsedSource,
  config: SlopGuardConfig,
  scope: { readonly declarationStarts: ReadonlySet<number>; readonly checked: boolean },
): Finding | null {
  const { declarationStarts, checked } = scope;
  const line = offsetToLine(parsed.lineStarts, comment.start);
  const fp = comment.type + ":" + comment.value.trim().replace(/\s+/g, " ");
  if (SUPPRESSION_DIRECTIVE_RE.test(comment.value)) {
    return createFinding({
      rule: "no-inline-suppression",
      path: parsed.relPath,
      line,
      fingerprint: fp,
      message:
        "Inline suppression directive is banned outside canonical `shim_paths` (even inside JSDoc).",
    });
  }
  if (isInsideJsxBraces(parsed, comment)) {
    return createFinding({
      rule: config.react ? "no-jsx-inline-comment" : "no-comments",
      path: parsed.relPath,
      line,
      fingerprint: fp,
      message: "JSX inline comment is banned in source files.",
    });
  }
  if (isAllowedMagicComment(comment, parsed, config)) {
    return null;
  }
  if (isDeclarationAttachedJsDoc(parsed, comment, declarationStarts)) {
    return null;
  }
  if (checked && isTypeOnlyJsDoc(comment)) {
    return null;
  }
  const detail =
    comment.type === "Line"
      ? "Line comment is banned in source files."
      : isValidJsDocBlock(comment)
        ? "Body-level JSDoc comment is banned; JSDoc is allowed only on top-level/member declarations."
        : "Non-JSDoc block comment is banned in source files.";
  return createFinding({
    rule: "no-comments",
    path: parsed.relPath,
    line,
    fingerprint: fp,
    message: detail,
  });
}

function extractPseudoCommentString(stmt: AstNode): string | null {
  const rawExpr = getNodeProp(stmt, "expression");
  if (rawExpr === null) {
    return null;
  }
  const expr = unwrapParens(rawExpr);
  if (expr.type === "Literal" && typeof expr["value"] === "string") {
    return ALLOWED_DIRECTIVE_LITERALS.has(expr["value"]) ? null : expr["value"];
  }
  if (expr.type === "UnaryExpression" && getStringProp(expr, "operator") === "void") {
    const arg = getNodeProp(expr, "argument");
    const inner = arg !== null ? unwrapParens(arg) : null;
    if (inner?.type === "Literal" && typeof inner["value"] === "string") {
      return inner["value"];
    }
  }
  return null;
}

function checkStringPseudoComments(parsed: ParsedSource): readonly Finding[] {
  const findings: Finding[] = [];
  walkAst(parsed.program, (node) => {
    if (node.type !== "ExpressionStatement") {
      return;
    }
    const textVal = extractPseudoCommentString(node);
    if (textVal !== null) {
      findings.push(
        createFinding({
          rule: "no-comments",
          path: parsed.relPath,
          line: offsetToLine(parsed.lineStarts, node.start ?? 0),
          fingerprint: "string:" + textVal,
          message: "Bare string-statement pseudo-comment is banned in source files.",
        }),
      );
    }
  });
  return findings;
}

/**
 * Inspect every raw oxc-parser comment and pseudo-comment statement in a source file.
 */
export function checkComments(
  parsed: ParsedSource,
  config: SlopGuardConfig,
  verifiedHeader?: string,
): readonly Finding[] {
  if (isUnderAny(parsed.relPath, config.shimPaths)) {
    return [];
  }
  const scope = {
    declarationStarts: collectDeclarationStarts(parsed.program),
    checked: checkedJs(parsed),
  };
  const findings: Finding[] = [];
  for (const comment of parsed.comments) {
    const finding = classifyDisallowedComment(comment, parsed, config, scope);
    if (
      verifiedHeader &&
      comment.start === 0 &&
      finding?.rule === "no-comments" &&
      parsed.text.slice(0, comment.end) === verifiedHeader
    )
      continue;
    if (finding !== null) {
      findings.push(finding);
    }
  }
  findings.push(...checkStringPseudoComments(parsed));
  return findings;
}
