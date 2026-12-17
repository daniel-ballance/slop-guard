/**
 * Lexical-scope-aware ambient impure global detection for pure `domain_paths`.
 */

import { createFinding, type Finding } from "../findings.ts";
import {
  getBoolProp,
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

const IMPURE_DIRECT_GLOBALS = new Set([
  "fetch",
  "process",
  "globalThis",
  "self",
  "global",
  "setTimeout",
  "setInterval",
  "setImmediate",
  "clearTimeout",
  "clearInterval",
  "clearImmediate",
  "queueMicrotask",
  "window",
  "document",
  "location",
  "navigator",
  "localStorage",
  "sessionStorage",
  "indexedDB",
  "WebSocket",
  "XMLHttpRequest",
  "EventSource",
  "BroadcastChannel",
  "Worker",
  "SharedWorker",
  "Temporal",
  "console",
  "performance",
]);

const IMPURE_STATIC_MEMBERS = new Set([
  "Date.now",
  "Math.random",
  "crypto.randomUUID",
  "crypto.getRandomValues",
  "crypto.subtle",
  "Intl.DateTimeFormat",
]);

const NON_COMPUTED_KEY_PARENTS = new Set([
  "MemberExpression",
  "Property",
  "MethodDefinition",
  "PropertyDefinition",
  "AccessorProperty",
  "TSPropertySignature",
  "TSMethodSignature",
]);

function recordPatternNames(node: AstNode | null, names: Set<string>): void {
  if (node === null) {
    return;
  }
  if (node.type === "Identifier") {
    const name = getStringProp(node, "name");
    if (name !== null) {
      names.add(name);
    }
    return;
  }
  if (node.type === "ObjectPattern") {
    for (const prop of getNodeArrayProp(node, "properties")) {
      recordPatternNames(getNodeProp(prop, "value") ?? getNodeProp(prop, "argument"), names);
    }
    return;
  }
  if (node.type === "ArrayPattern") {
    for (const el of getNodeArrayProp(node, "elements")) {
      recordPatternNames(el, names);
    }
    return;
  }
  if (node.type === "AssignmentPattern") {
    recordPatternNames(getNodeProp(node, "left"), names);
  } else if (node.type === "RestElement") {
    recordPatternNames(getNodeProp(node, "argument"), names);
  }
}

function recordScopeStatements(stmts: readonly AstNode[], names: Set<string>): void {
  for (const stmt of stmts) {
    if (getBoolProp(stmt, "declare")) {
      continue;
    }
    if (stmt.type === "VariableDeclaration") {
      for (const decl of getNodeArrayProp(stmt, "declarations")) {
        recordPatternNames(getNodeProp(decl, "id"), names);
      }
    } else if (stmt.type === "FunctionDeclaration" || stmt.type === "ClassDeclaration") {
      recordPatternNames(getNodeProp(stmt, "id"), names);
    } else if (stmt.type === "ImportDeclaration") {
      for (const spec of getNodeArrayProp(stmt, "specifiers")) {
        recordPatternNames(getNodeProp(spec, "local"), names);
      }
    }
  }
}

function collectLexicalShadowed(parents: readonly AstNode[]): ReadonlySet<string> {
  const names = new Set<string>();
  for (const ancestor of parents) {
    if (ancestor.type === "Program" || ancestor.type === "BlockStatement") {
      recordScopeStatements(getNodeArrayProp(ancestor, "body"), names);
    } else if (
      ancestor.type === "FunctionDeclaration" ||
      ancestor.type === "FunctionExpression" ||
      ancestor.type === "ArrowFunctionExpression"
    ) {
      for (const param of getNodeArrayProp(ancestor, "params")) {
        recordPatternNames(param, names);
      }
    } else if (ancestor.type === "CatchClause") {
      recordPatternNames(getNodeProp(ancestor, "param"), names);
    }
  }
  return names;
}

function isPropertyOrTypePosition(node: AstNode, parent: AstNode | null): boolean {
  if (parent === null) {
    return false;
  }
  if (parent.type === "LabeledStatement" && getNodeProp(parent, "label") === node) {
    return true;
  }
  if (NON_COMPUTED_KEY_PARENTS.has(parent.type) && parent["computed"] !== true) {
    const keyProp = parent.type === "MemberExpression" ? "property" : "key";
    if (getNodeProp(parent, keyProp) === node) {
      return true;
    }
  }
  return (
    parent.type.startsWith("TS") &&
    parent.type !== "TSAsExpression" &&
    parent.type !== "TSSatisfiesExpression" &&
    parent.type !== "TSNonNullExpression"
  );
}

function recordDestructuredImpureMembers(
  pattern: AstNode,
  initName: string,
  offset: number,
  out: { readonly line: number; readonly symbol: string }[],
): void {
  for (const prop of getNodeArrayProp(pattern, "properties")) {
    const key = getNodeProp(prop, "key");
    const keyName = key !== null ? (getStringProp(key, "name") ?? staticStringValue(key)) : null;
    if (keyName !== null && IMPURE_STATIC_MEMBERS.has(`${initName}.${keyName}`)) {
      out.push({ line: offset, symbol: `${initName}.${keyName}` });
    }
  }
}

function inspectDomainDeclarator(
  node: AstNode,
  dateAliases: Set<string>,
  destructuredFindings: { readonly line: number; readonly symbol: string }[],
): void {
  const idNode = getNodeProp(node, "id");
  const initRaw = getNodeProp(node, "init");
  if (idNode === null || initRaw === null) {
    return;
  }
  const init = unwrapExpr(initRaw);
  const initName = init.type === "Identifier" ? getStringProp(init, "name") : null;
  if (initName === null) {
    return;
  }
  if (idNode.type === "Identifier" && dateAliases.has(initName)) {
    const local = getStringProp(idNode, "name");
    if (local !== null) {
      dateAliases.add(local);
    }
  } else if (idNode.type === "ObjectPattern") {
    recordDestructuredImpureMembers(idNode, initName, node.start ?? 0, destructuredFindings);
  }
}

function collectDateAndMathAliases(program: AstNode): {
  readonly dateAliases: ReadonlySet<string>;
  readonly destructuredFindings: readonly { readonly line: number; readonly symbol: string }[];
} {
  const dateAliases = new Set(["Date"]);
  const destructuredFindings: { readonly line: number; readonly symbol: string }[] = [];
  walkAst(program, (node) => {
    if (node.type === "VariableDeclarator") {
      inspectDomainDeclarator(node, dateAliases, destructuredFindings);
    }
  });
  return { dateAliases, destructuredFindings };
}

function isImpureMemberKey(
  objName: string,
  prop: string,
  shadowed: ReadonlySet<string>,
  dateAliases: ReadonlySet<string>,
): boolean {
  if (dateAliases.has(objName) && prop === "now" && !shadowed.has("Date")) {
    return true;
  }
  return !shadowed.has(objName) && IMPURE_STATIC_MEMBERS.has(`${objName}.${prop}`);
}

function purityFinding(relPath: string, line: number, symbol: string, message: string): Finding {
  return createFinding({ rule: "domain-purity", path: relPath, line, symbol, message });
}

function checkImpureMember(
  node: AstNode,
  parsed: ParsedSource,
  shadowed: ReadonlySet<string>,
  dateAliases: ReadonlySet<string>,
  line: number,
): Finding | null {
  const objRaw = getNodeProp(node, "object");
  const obj = objRaw !== null ? unwrapExpr(objRaw) : null;
  const prop = staticMemberName(node);
  if (obj?.type === "MetaProperty" && prop === "env") {
    return purityFinding(
      parsed.relPath,
      line,
      "import.meta.env",
      "Ambient `import.meta.env` access is banned in pure `domain_paths`.",
    );
  }
  const objName = obj?.type === "Identifier" ? getStringProp(obj, "name") : null;
  if (
    objName === null ||
    prop === null ||
    !isImpureMemberKey(objName, prop, shadowed, dateAliases)
  ) {
    return null;
  }
  const key = `${objName}.${prop}`;
  return purityFinding(
    parsed.relPath,
    line,
    key,
    `Ambient non-deterministic call '${key}' is banned in pure \`domain_paths\`.`,
  );
}

function checkDateCallOrNew(
  node: AstNode,
  parsed: ParsedSource,
  shadowed: ReadonlySet<string>,
  dateAliases: ReadonlySet<string>,
  line: number,
): Finding | null {
  const calleeRaw = getNodeProp(node, "callee");
  const callee = calleeRaw !== null ? unwrapExpr(calleeRaw) : null;
  const name = callee?.type === "Identifier" ? getStringProp(callee, "name") : null;
  if (name === null || !dateAliases.has(name) || shadowed.has("Date")) {
    return null;
  }
  const args = getNodeArrayProp(node, "arguments");
  if (node.type === "CallExpression") {
    return purityFinding(
      parsed.relPath,
      line,
      `${name}()`,
      `Ambient clock call \`${name}()\` is banned in pure \`domain_paths\`; inject a clock port.`,
    );
  }
  if (args.length === 0 || args.some((arg) => arg.type === "SpreadElement")) {
    return purityFinding(
      parsed.relPath,
      line,
      `new ${name}()`,
      `Ambient clock \`new ${name}()\` is banned in pure \`domain_paths\`; inject a clock port.`,
    );
  }
  return null;
}

function inspectDomainAstNode(
  node: AstNode,
  parents: readonly AstNode[],
  parsed: ParsedSource,
  dateAliases: ReadonlySet<string>,
): Finding | null {
  const shadowed = collectLexicalShadowed(parents);
  const parent = parents[parents.length - 1] ?? null;
  const line = offsetToLine(parsed.lineStarts, node.start ?? 0);
  if (node.type === "NewExpression" || node.type === "CallExpression") {
    return checkDateCallOrNew(node, parsed, shadowed, dateAliases, line);
  }
  if (node.type === "MemberExpression") {
    return checkImpureMember(node, parsed, shadowed, dateAliases, line);
  }
  if (node.type !== "Identifier" || isPropertyOrTypePosition(node, parent)) {
    return null;
  }
  const name = getStringProp(node, "name");
  if (name === null || !IMPURE_DIRECT_GLOBALS.has(name) || shadowed.has(name)) {
    return null;
  }
  return purityFinding(
    parsed.relPath,
    line,
    name,
    `Ambient impure global '${name}' is banned in pure \`domain_paths\`; inject via port.`,
  );
}

/**
 * Scan a pure domain module for unshadowed ambient impure globals, clocks, and RNG calls.
 */
export function checkDomainImpureGlobals(parsed: ParsedSource): readonly Finding[] {
  const { dateAliases, destructuredFindings } = collectDateAndMathAliases(parsed.program);
  const findings: Finding[] = destructuredFindings.map((item) =>
    purityFinding(
      parsed.relPath,
      offsetToLine(parsed.lineStarts, item.line),
      item.symbol,
      `Destructuring non-deterministic member '${item.symbol}' is banned in pure \`domain_paths\`.`,
    ),
  );
  walkAst(parsed.program, (node, parents) => {
    const found = inspectDomainAstNode(node, parents, parsed, dateAliases);
    if (found !== null) {
      findings.push(found);
    }
  });
  return findings;
}
