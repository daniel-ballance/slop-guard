/**
 * Shared oxc-parser wrapper, line lookup index, and typed ESTree/TS AST traversal helpers.
 */

import { AsyncLocalStorage } from "node:async_hooks";
import { parseSync } from "oxc-parser";
import { extractSvelteTypeScript } from "./svelte.ts";

export interface RawComment {
  readonly type: "Line" | "Block";
  readonly value: string;
  readonly start: number;
  readonly end: number;
}

export interface AstNode {
  readonly type: string;
  readonly start?: number;
  readonly end?: number;
  readonly [key: string]: unknown;
}

export interface ParsedSource {
  readonly relPath: string;
  readonly text: string;
  readonly lines: readonly string[];
  readonly lineStarts: readonly number[];
  readonly program: AstNode;
  readonly comments: readonly RawComment[];
  readonly errors: readonly string[];
}

/**
 * Type guard verifying a value is a plain non-array record.
 */
export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * Type guard verifying a value is an ESTree/oxc AST node.
 */
export function isAstNode(value: unknown): value is AstNode {
  return isRecord(value) && typeof value["type"] === "string";
}

/**
 * Read a child AST node property safely.
 */
export function getNodeProp(node: AstNode, key: string): AstNode | null {
  const value = node[key];
  return isAstNode(value) ? value : null;
}

/**
 * Read a child array of AST nodes safely.
 */
export function getNodeArrayProp(node: AstNode, key: string): readonly AstNode[] {
  const value = node[key];
  if (!Array.isArray(value)) {
    return [];
  }
  return value.filter((item): item is AstNode => isAstNode(item));
}

/**
 * Read a string property from an AST node safely.
 */
export function getStringProp(node: AstNode, key: string): string | null {
  const value = node[key];
  return typeof value === "string" ? value : null;
}

/**
 * Read a boolean property from an AST node safely.
 */
export function getBoolProp(node: AstNode, key: string): boolean {
  return node[key] === true;
}

/**
 * Compute byte/UTF-16 line start offsets for fast 1-based line number resolution.
 */
function buildLineStarts(text: string): readonly number[] {
  const starts: number[] = [0];
  for (let i = 0; i < text.length; i += 1) {
    if (text.charCodeAt(i) === 10) {
      starts.push(i + 1);
    }
  }
  return starts;
}

/**
 * Convert a 0-based character offset to a 1-based line number.
 */
export function offsetToLine(lineStarts: readonly number[], offset: number): number {
  let low = 0;
  let high = lineStarts.length - 1;
  while (low <= high) {
    const mid = (low + high) >> 1;
    const start = lineStarts[mid] ?? 0;
    if (start <= offset) {
      low = mid + 1;
    } else {
      high = mid - 1;
    }
  }
  return Math.max(1, high + 1);
}

/**
 * Parse a TypeScript/TSX/JS/Svelte-TS source file with oxc-parser including semantic syntax checks.
 */
export function parseSource(relPath: string, text: string): ParsedSource {
  const cache = comparison.getStore();
  const prior = cache?.get(relPath);
  if (prior?.input === text) return prior.parsed;
  const parsed = parseText(relPath, text);
  cache?.set(relPath, { input: text, parsed });
  return parsed;
}

const comparison = new AsyncLocalStorage<Map<string, { input: string; parsed: ParsedSource }>>();

export function reuseParses<T>(check: () => T): T {
  return comparison.run(new Map(), check);
}

function parseText(relPath: string, text: string): ParsedSource {
  const isSvelte = relPath.toLowerCase().endsWith(".svelte");
  const effectiveText = isSvelte ? (extractSvelteTypeScript(text) ?? "") : text;
  const parsePath = isSvelte ? `${relPath}.ts` : relPath;
  const result = parseSync(parsePath, effectiveText, { showSemanticErrors: true });
  const errors = result.errors.map((err) => err.message);
  const comments: RawComment[] = result.comments
    .filter((comment) => comment.start !== 0 || !effectiveText.startsWith("#!"))
    .map((comment) => ({
      type: comment.type,
      value: comment.value,
      start: comment.start,
      end: comment.end,
    }));
  const programValue: unknown = result.program;
  const program: AstNode = isAstNode(programValue) ? programValue : { type: "Program", body: [] };
  const rawLines = effectiveText.split(/\r?\n/);
  const lines = effectiveText.endsWith("\n") ? rawLines.slice(0, -1) : rawLines;
  return {
    relPath,
    text: effectiveText,
    lines,
    lineStarts: buildLineStarts(effectiveText),
    program,
    comments,
    errors,
  };
}

/**
 * Walk every AST node in preorder, passing node and parent stack to the visitor.
 */
export function walkAst(
  root: AstNode,
  visit: (node: AstNode, parents: readonly AstNode[]) => void,
): void {
  const parents: AstNode[] = [];
  const pending: (AstNode | null)[] = [root];
  while (pending.length) {
    const node = pending.pop();
    if (!node) {
      parents.pop();
      continue;
    }
    visit(node, parents);
    parents.push(node);
    pending.push(null);
    const children: AstNode[] = [];
    for (const value of Object.values(node)) {
      if (isAstNode(value)) children.push(value);
      else if (Array.isArray(value))
        for (const item of value.filter(isAstNode)) children.push(item);
    }
    for (let i = children.length - 1; i >= 0; i--) pending.push(children[i] ?? null);
  }
}

/**
 * Strip ParenthesizedExpression wrappers around an expression node.
 */
export function unwrapParens(node: AstNode): AstNode {
  let current = node;
  while (current.type === "ParenthesizedExpression") {
    const inner = getNodeProp(current, "expression");
    if (inner === null) {
      break;
    }
    current = inner;
  }
  return current;
}

/**
 * Strip transparent expression wrappers (parens, TS casts/satisfies/non-null, optional chaining).
 */
export function unwrapExpr(node: AstNode): AstNode {
  let current = node;
  while (
    current.type === "ParenthesizedExpression" ||
    current.type === "TSAsExpression" ||
    current.type === "TSTypeAssertion" ||
    current.type === "TSSatisfiesExpression" ||
    current.type === "TSNonNullExpression" ||
    current.type === "ChainExpression"
  ) {
    const inner = getNodeProp(current, "expression");
    if (inner === null) {
      break;
    }
    current = inner;
  }
  return current;
}

function extractStaticTemplate(node: AstNode): string | null {
  const exprs = getNodeArrayProp(node, "expressions");
  const quasis = getNodeArrayProp(node, "quasis");
  if (exprs.length !== 0 || quasis.length !== 1) {
    return null;
  }
  const val = quasis[0]?.["value"];
  return isRecord(val) && typeof val["cooked"] === "string" ? val["cooked"] : null;
}

/**
 * Extract a static string value from a Literal, static TemplateLiteral, or `+` concatenation.
 */
export function staticStringValue(node: AstNode | null): string | null {
  if (node === null) {
    return null;
  }
  const inner = unwrapParens(node);
  if (inner.type === "Literal") {
    return typeof inner["value"] === "string" ? inner["value"] : null;
  }
  if (inner.type === "BinaryExpression" && getStringProp(inner, "operator") === "+") {
    const left = staticStringValue(getNodeProp(inner, "left"));
    const right = staticStringValue(getNodeProp(inner, "right"));
    return left !== null && right !== null ? `${left}${right}` : null;
  }
  return inner.type === "TemplateLiteral" ? extractStaticTemplate(inner) : null;
}

/**
 * Resolve the static member name on a MemberExpression (`obj.foo` or `obj["foo"]`).
 */
export function staticMemberName(node: AstNode): string | null {
  if (node.type !== "MemberExpression") {
    return null;
  }
  const prop = getNodeProp(node, "property");
  if (prop === null) {
    return null;
  }
  if (!getBoolProp(node, "computed")) {
    return prop.type === "Identifier" ? getStringProp(prop, "name") : null;
  }
  return staticStringValue(prop);
}

const TOP_LEVEL_DOC_TYPES = new Set<string>([
  "ExportNamedDeclaration",
  "ExportDefaultDeclaration",
  "ExportAllDeclaration",
  "FunctionDeclaration",
  "ClassDeclaration",
  "TSInterfaceDeclaration",
  "TSTypeAliasDeclaration",
  "TSEnumDeclaration",
  "TSModuleDeclaration",
  "TSDeclareFunction",
  "VariableDeclaration",
]);

const MEMBER_DOC_TYPES = new Set<string>([
  "MethodDefinition",
  "PropertyDefinition",
  "AccessorProperty",
  "TSParameterProperty",
  "TSPropertySignature",
  "TSMethodSignature",
  "TSCallSignatureDeclaration",
  "TSConstructSignatureDeclaration",
  "TSIndexSignature",
  "TSEnumMember",
]);

/**
 * Collect offsets where declaration-attached JSDoc is permitted (module top-level & type/class members only).
 */
export function collectDeclarationStarts(program: AstNode): ReadonlySet<number> {
  const starts = new Set<number>();
  for (const stmt of getNodeArrayProp(program, "body")) {
    if (typeof stmt.start === "number" && TOP_LEVEL_DOC_TYPES.has(stmt.type)) {
      starts.add(stmt.start);
    }
  }
  walkAst(program, (node) => {
    if (typeof node.start === "number" && MEMBER_DOC_TYPES.has(node.type)) {
      starts.add(node.start);
    }
  });
  return starts;
}
