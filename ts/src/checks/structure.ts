/**
 * Anti-monolith checks: file/function LOC, nesting depth, class methods, and junk drawers.
 */

import { normalizeRelPath, type SlopGuardConfig } from "../config.ts";
import { createFinding, type Finding } from "../findings.ts";
import {
  getNodeArrayProp,
  getNodeProp,
  getStringProp,
  isAstNode,
  offsetToLine,
  walkAst,
  type AstNode,
  type ParsedSource,
} from "../syntax.ts";

const JUNK_DRAWER_NAMES = new Set([
  "util",
  "utils",
  "utilities",
  "helper",
  "helpers",
  "common",
  "misc",
  "shared",
  "shared_utils",
  "shared-utils",
]);

const JUNK_SUFFIX_RE =
  /(?:^|[_.-])(?:utils?|utilities|helpers?|misc)$|(?:Utils?|Utilities|Helpers?|Misc)$/;

const FUNCTION_TYPES = new Set([
  "FunctionDeclaration",
  "FunctionExpression",
  "ArrowFunctionExpression",
]);

const BRANCH_TYPES = new Set([
  "IfStatement",
  "ForStatement",
  "ForInStatement",
  "ForOfStatement",
  "WhileStatement",
  "DoWhileStatement",
  "SwitchStatement",
  "TryStatement",
]);

function stripMatchingSourceRoot(relPath: string, sourceRoots: readonly string[]): string {
  const norm = normalizeRelPath(relPath);
  let bestPrefix = "";
  for (const rawRoot of sourceRoots) {
    const clean = normalizeRelPath(rawRoot);
    if (clean.length > bestPrefix.length && norm.startsWith(`${clean}/`)) {
      bestPrefix = clean;
    }
  }
  return bestPrefix.length > 0 ? norm.slice(bestPrefix.length + 1) : norm;
}

function isJunkDrawerPath(relPath: string, sourceRoots: readonly string[]): string | null {
  const parts = stripMatchingSourceRoot(relPath, sourceRoots).split("/");
  const fileName = parts[parts.length - 1] ?? "";
  const stem = fileName.replace(/\.(?:d\.)?(?:[cm]?[tj]sx?)$/i, "");
  if (JUNK_DRAWER_NAMES.has(stem.toLowerCase()) || JUNK_SUFFIX_RE.test(stem)) {
    return stem;
  }
  for (const segment of parts.slice(0, -1)) {
    if (JUNK_DRAWER_NAMES.has(segment.toLowerCase()) || JUNK_SUFFIX_RE.test(segment)) {
      return segment;
    }
  }
  return null;
}

function resolveMethodBaseName(parent: AstNode, parents: readonly AstNode[]): string {
  const key = getNodeProp(parent, "key");
  const methodName = (key !== null ? getStringProp(key, "name") : null) ?? "method";
  const ownerClass = parents
    .toReversed()
    .find((item) => item.type === "ClassDeclaration" || item.type === "ClassExpression");
  const classId = ownerClass !== undefined ? getNodeProp(ownerClass, "id") : null;
  const className = (classId !== null ? getStringProp(classId, "name") : null) ?? "Class";
  return `${className}.${methodName}`;
}

function readNamedProp(node: AstNode | undefined, key: string): string | null {
  if (node === undefined) {
    return null;
  }
  const child = getNodeProp(node, key);
  return child !== null ? getStringProp(child, "name") : null;
}

function findEnclosingStructuralName(parents: readonly AstNode[]): string {
  for (let i = parents.length - 1; i >= 0; i -= 1) {
    const ancestor = parents[i];
    if (ancestor === undefined) {
      continue;
    }
    if (ancestor.type === "MethodDefinition" || ancestor.type === "PropertyDefinition") {
      return resolveMethodBaseName(ancestor, parents.slice(0, i));
    }
    if (
      ancestor.type === "FunctionDeclaration" ||
      ancestor.type === "ClassDeclaration" ||
      ancestor.type === "VariableDeclarator"
    ) {
      const name = readNamedProp(ancestor, "id");
      if (name !== null) {
        return name;
      }
    }
  }
  return "<module>";
}

function resolveFunctionBaseName(node: AstNode, parents: readonly AstNode[]): string {
  const direct = readNamedProp(node, "id");
  if (direct !== null) {
    return direct;
  }
  const parent = parents[parents.length - 1];
  if (parent?.type === "MethodDefinition" || parent?.type === "PropertyDefinition") {
    return resolveMethodBaseName(parent, parents);
  }
  const fromParent =
    parent?.type === "VariableDeclarator"
      ? readNamedProp(parent, "id")
      : parent?.type === "Property"
        ? readNamedProp(parent, "key")
        : null;
  return fromParent ?? `${findEnclosingStructuralName(parents)}>anon`;
}

function uniqueSymbol(baseName: string, counts: Map<string, number>): string {
  const seen = counts.get(baseName) ?? 0;
  counts.set(baseName, seen + 1);
  return seen === 0 ? baseName : `${baseName}#${String(seen + 1)}`;
}

function maxNestingInside(node: AstNode, depth: number): number {
  let maxDepth = depth;
  const descend = (child: AstNode, isElseIf: boolean): void => {
    if (FUNCTION_TYPES.has(child.type) || child.type === "StaticBlock") {
      return;
    }
    const nextDepth = BRANCH_TYPES.has(child.type) && !isElseIf ? depth + 1 : depth;
    const childMax = maxNestingInside(child, nextDepth);
    if (childMax > maxDepth) {
      maxDepth = childMax;
    }
  };

  for (const [key, value] of Object.entries(node)) {
    if (key === "type" || key === "start" || key === "end") {
      continue;
    }
    if (isAstNode(value)) {
      const isElseIf =
        node.type === "IfStatement" && key === "alternate" && value.type === "IfStatement";
      descend(value, isElseIf);
    } else if (Array.isArray(value)) {
      for (const item of value) {
        if (isAstNode(item)) {
          descend(item, false);
        }
      }
    }
  }
  return maxDepth;
}

function isCallableClassMember(member: AstNode): boolean {
  if (member.type === "MethodDefinition") {
    return getStringProp(member, "kind") !== "constructor";
  }
  if (member.type === "PropertyDefinition") {
    const val = getNodeProp(member, "value");
    return val?.type === "ArrowFunctionExpression" || val?.type === "FunctionExpression";
  }
  return false;
}

function isPublicClassMethod(member: AstNode): boolean {
  if (!isCallableClassMember(member)) {
    return false;
  }
  const access = getStringProp(member, "accessibility");
  if (access === "private" || access === "protected") {
    return false;
  }
  const key = getNodeProp(member, "key");
  if (key?.type === "PrivateIdentifier") {
    return false;
  }
  if (access === "public") {
    return true;
  }
  const name = (key !== null ? getStringProp(key, "name") : null) ?? "";
  return !name.startsWith("_");
}

function checkCallableSpanAndNesting(
  node: AstNode,
  body: AstNode | null,
  symbol: string,
  parsed: ParsedSource,
  config: SlopGuardConfig,
): readonly Finding[] {
  const findings: Finding[] = [];
  const startLine = offsetToLine(parsed.lineStarts, node.start ?? 0);
  const endLine = offsetToLine(parsed.lineStarts, node.end ?? 0);
  const spanLines = endLine - startLine + 1;

  if (spanLines > config.maxFunctionLoc) {
    findings.push(
      createFinding({
        rule: "max-function-loc",
        path: parsed.relPath,
        line: startLine,
        symbol,
        metricValue: spanLines,
        message: `Function '${symbol}' is ${String(spanLines)} lines (limit ${String(config.maxFunctionLoc)}).`,
      }),
    );
  }
  if (body !== null) {
    const nesting = maxNestingInside(body, 0);
    if (nesting > config.maxNestingDepth) {
      findings.push(
        createFinding({
          rule: "max-nesting-depth",
          path: parsed.relPath,
          line: startLine,
          symbol,
          metricValue: nesting,
          message: `Function '${symbol}' nesting depth is ${String(nesting)} (limit ${String(config.maxNestingDepth)}).`,
        }),
      );
    }
  }
  return findings;
}

function checkClassNode(
  node: AstNode,
  parsed: ParsedSource,
  config: SlopGuardConfig,
  classCounts: Map<string, number>,
): Finding | null {
  const body = getNodeProp(node, "body");
  const members = body !== null ? getNodeArrayProp(body, "body") : [];
  const publicCount = members.filter((member) => isPublicClassMethod(member)).length;
  if (publicCount <= config.maxPublicMethods) {
    return null;
  }
  const idNode = getNodeProp(node, "id");
  const baseName = (idNode !== null ? getStringProp(idNode, "name") : null) ?? "<class>";
  const className = uniqueSymbol(baseName, classCounts);
  return createFinding({
    rule: "max-class-methods",
    path: parsed.relPath,
    line: offsetToLine(parsed.lineStarts, node.start ?? 0),
    symbol: className,
    metricValue: publicCount,
    message: `Class '${className}' defines ${String(publicCount)} public methods (limit ${String(config.maxPublicMethods)}).`,
  });
}

function walkStructureAst(
  parsed: ParsedSource,
  config: SlopGuardConfig,
  findings: Finding[],
): void {
  const fnCounts = new Map<string, number>();
  const classCounts = new Map<string, number>();
  walkAst(parsed.program, (node, parents) => {
    if (FUNCTION_TYPES.has(node.type)) {
      const symbol = uniqueSymbol(resolveFunctionBaseName(node, parents), fnCounts);
      findings.push(
        ...checkCallableSpanAndNesting(node, getNodeProp(node, "body"), symbol, parsed, config),
      );
    } else if (node.type === "StaticBlock") {
      const symbol = uniqueSymbol(`${findEnclosingStructuralName(parents)}.static`, fnCounts);
      findings.push(...checkCallableSpanAndNesting(node, node, symbol, parsed, config));
    } else if (node.type === "ClassDeclaration" || node.type === "ClassExpression") {
      const classFinding = checkClassNode(node, parsed, config, classCounts);
      if (classFinding !== null) {
        findings.push(classFinding);
      }
    }
  });
}

/**
 * Check file LOC, junk-drawer naming, function/static-block LOC, nesting depth, and class method count.
 */
export function checkFileStructure(
  parsed: ParsedSource,
  config: SlopGuardConfig,
  isTestFile: boolean,
): readonly Finding[] {
  const findings: Finding[] = [];
  const loc = parsed.lines.length;
  const maxLoc = isTestFile ? config.maxTestFileLoc : config.maxFileLoc;
  if (loc > maxLoc) {
    findings.push(
      createFinding({
        rule: isTestFile ? "max-test-file-loc" : "max-file-loc",
        path: parsed.relPath,
        line: 1,
        metricValue: loc,
        message: `File has ${String(loc)} lines (limit ${String(maxLoc)}).`,
      }),
    );
  }
  if (isTestFile) {
    return findings;
  }
  const junkName = isJunkDrawerPath(parsed.relPath, config.sourceRoots);
  if (junkName !== null) {
    findings.push(
      createFinding({
        rule: "no-junk-drawer-module",
        path: parsed.relPath,
        line: 1,
        symbol: junkName,
        message: `Grab-bag module/directory name '${junkName}' is banned; name by domain cohesion.`,
      }),
    );
  }
  const topNesting = maxNestingInside(parsed.program, 0);
  if (topNesting > config.maxNestingDepth) {
    findings.push(
      createFinding({
        rule: "max-nesting-depth",
        path: parsed.relPath,
        line: 1,
        symbol: "<module>",
        metricValue: topNesting,
        message: `Module top-level nesting depth is ${String(topNesting)} (limit ${String(config.maxNestingDepth)}).`,
      }),
    );
  }
  walkStructureAst(parsed, config, findings);
  return findings;
}
