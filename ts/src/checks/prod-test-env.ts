import { bindingsFor, nameOf } from "./bindings.ts";
import { collectModuleSpecifiers } from "./module-specifiers.ts";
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

const BANNED_TEST_ENV_VARS = new Set([
  "VITEST",
  "VITEST_WORKER_ID",
  "JEST_WORKER_ID",
  "NODE_TEST_CONTEXT",
]);

interface EnvBindings {
  readonly scope: ReturnType<typeof bindingsFor>;
  readonly envAliases: ReadonlySet<string>;
  readonly nodeEnvAliases: ReadonlySet<string>;
  readonly destructuredFindings: readonly { readonly line: number; readonly symbol: string }[];
}

function isProcessEnvExpr(node: AstNode | null, { scope, envAliases }: EnvBindings): boolean {
  if (node === null) {
    return false;
  }
  const inner = unwrapExpr(node);
  if (inner.type === "Identifier") {
    return envAliases.has(getStringProp(inner, "name") ?? "");
  }
  if (inner.type === "MemberExpression" && staticMemberName(inner) === "env") {
    const obj = getNodeProp(inner, "object");
    const objUnwrapped = obj !== null ? scope.value(obj) : null;
    return (
      nameOf(objUnwrapped) === "process" ||
      objUnwrapped?.type === "MetaProperty" ||
      (!!objUnwrapped &&
        staticMemberName(objUnwrapped) === "process" &&
        nameOf(getNodeProp(objUnwrapped, "object")) === "globalThis")
    );
  }
  return false;
}

function isNodeEnvExpr(node: AstNode | null, bindings: EnvBindings): boolean {
  if (node === null) {
    return false;
  }
  const inner = unwrapExpr(node);
  if (inner.type === "Identifier") {
    return bindings.nodeEnvAliases.has(getStringProp(inner, "name") ?? "");
  }
  if (inner.type === "MemberExpression") {
    const prop = staticMemberName(inner);
    return (
      (prop === "NODE_ENV" || prop === "MODE") &&
      isProcessEnvExpr(getNodeProp(inner, "object"), bindings)
    );
  }
  return false;
}

function recordDestructuredEnvPattern(
  pattern: AstNode,
  offset: number,
  nodeEnvAliases: Set<string>,
  destructuredFindings: { readonly line: number; readonly symbol: string }[],
): void {
  for (const prop of getNodeArrayProp(pattern, "properties")) {
    const key = getNodeProp(prop, "key");
    const val = getNodeProp(prop, "value");
    const keyName = key !== null ? (getStringProp(key, "name") ?? staticStringValue(key)) : null;
    const valName = val?.type === "Identifier" ? getStringProp(val, "name") : null;
    if (keyName !== null && BANNED_TEST_ENV_VARS.has(keyName)) {
      destructuredFindings.push({ line: offset, symbol: `process.env.${keyName}` });
    } else if ((keyName === "NODE_ENV" || keyName === "MODE") && valName !== null) {
      nodeEnvAliases.add(valName);
    }
  }
}

function collectEnvBindings(program: AstNode): EnvBindings {
  const envAliases = new Set<string>();
  for (const stmt of getNodeArrayProp(program, "body")) {
    if (!["node:process", "process"].includes(staticStringValue(getNodeProp(stmt, "source")) ?? ""))
      continue;
    for (const item of getNodeArrayProp(stmt, "specifiers")) {
      if (nameOf(getNodeProp(item, "imported")) === "env")
        envAliases.add(nameOf(getNodeProp(item, "local")));
    }
  }
  const nodeEnvAliases = new Set<string>();
  const destructuredFindings: { readonly line: number; readonly symbol: string }[] = [];
  const state: EnvBindings = {
    scope: bindingsFor(program),
    envAliases,
    nodeEnvAliases,
    destructuredFindings,
  };

  walkAst(program, (node) => {
    if (node.type !== "VariableDeclarator") {
      return;
    }
    const id = getNodeProp(node, "id");
    const init = getNodeProp(node, "init");
    if (id === null || init === null) {
      return;
    }
    if (isProcessEnvExpr(init, state)) {
      if (id.type === "Identifier") {
        const name = getStringProp(id, "name");
        if (name !== null) {
          envAliases.add(name);
        }
      } else if (id.type === "ObjectPattern") {
        recordDestructuredEnvPattern(id, node.start ?? 0, nodeEnvAliases, destructuredFindings);
      }
      return;
    }
    if (id.type === "Identifier" && isNodeEnvExpr(init, state)) {
      const name = getStringProp(id, "name");
      if (name !== null) {
        nodeEnvAliases.add(name);
      }
    }
  });
  return state;
}

function checkMemberTestEnv(
  node: AstNode,
  parsed: ParsedSource,
  bindings: EnvBindings,
  line: number,
): Finding | null {
  const prop =
    staticMemberName(node) ?? bindingsFor(parsed.program).string(getNodeProp(node, "property"));
  const obj = getNodeProp(node, "object");
  if (prop !== null && BANNED_TEST_ENV_VARS.has(prop) && isProcessEnvExpr(obj, bindings)) {
    return createFinding({
      rule: "no-test-detection-in-src",
      path: parsed.relPath,
      line,
      symbol: `process.env.${prop}`,
      message: `Production code must not branch on \`process.env.${prop}\`.`,
    });
  }
  if (prop === "vitest" && obj?.type === "MetaProperty") {
    return createFinding({
      rule: "no-test-detection-in-src",
      path: parsed.relPath,
      line,
      symbol: "import.meta.vitest",
      message: "Production code must not branch on `import.meta.vitest`.",
    });
  }
  return null;
}

function isTypeofDescribe(node: AstNode | null): boolean {
  if (node === null) {
    return false;
  }
  const inner = unwrapExpr(node);
  return (
    inner.type === "UnaryExpression" &&
    getStringProp(inner, "operator") === "typeof" &&
    getStringProp(getNodeProp(inner, "argument") ?? { type: "" }, "name") === "describe"
  );
}

function checkBinaryPair(
  envNode: AstNode | null,
  litNode: AstNode | null,
  parsed: ParsedSource,
  bindings: EnvBindings,
  line: number,
): Finding | null {
  const lit = staticStringValue(litNode);
  if (lit === "test" && isNodeEnvExpr(envNode, bindings)) {
    return createFinding({
      rule: "no-test-detection-in-src",
      path: parsed.relPath,
      line,
      symbol: "NODE_ENV===test",
      message: "Production code must not branch on `NODE_ENV === 'test'`; inject test doubles.",
    });
  }
  if (lit === "function" && isTypeofDescribe(envNode)) {
    return createFinding({
      rule: "no-test-detection-in-src",
      path: parsed.relPath,
      line,
      symbol: "typeof describe",
      message: "Production code must not probe global test runner `describe`.",
    });
  }
  return null;
}

function checkNodeEnvTestBinary(
  node: AstNode,
  parsed: ParsedSource,
  bindings: EnvBindings,
  line: number,
): Finding | null {
  const op = getStringProp(node, "operator");
  const left = getNodeProp(node, "left");
  const right = getNodeProp(node, "right");
  const key = bindingsFor(parsed.program).string(left);
  if (op === "in" && key && BANNED_TEST_ENV_VARS.has(key) && isProcessEnvExpr(right, bindings))
    return createFinding({
      rule: "no-test-detection-in-src",
      path: parsed.relPath,
      line,
      symbol: key,
      message: "Production code must not probe test runner environment keys.",
    });
  if (op === "in" && staticStringValue(left) === "__vitest_worker__") {
    return createFinding({
      rule: "no-test-detection-in-src",
      path: parsed.relPath,
      line,
      symbol: "__vitest_worker__",
      message: "Production code must not probe `__vitest_worker__` on globalThis.",
    });
  }
  if (op !== "===" && op !== "==" && op !== "!==" && op !== "!=") {
    return null;
  }
  return (
    checkBinaryPair(left, right, parsed, bindings, line) ??
    checkBinaryPair(right, left, parsed, bindings, line)
  );
}

function checkArrayIncludesNodeEnv(
  node: AstNode,
  parsed: ParsedSource,
  bindings: EnvBindings,
  line: number,
): Finding | null {
  const callee = getNodeProp(node, "callee");
  if (callee?.type !== "MemberExpression" || staticMemberName(callee) !== "includes") {
    return null;
  }
  const obj = getNodeProp(callee, "object");
  const firstArg = getNodeArrayProp(node, "arguments")[0] ?? null;
  const argUnwrapped =
    firstArg?.type === "LogicalExpression" ? getNodeProp(firstArg, "left") : firstArg;
  const hasTestElem =
    obj?.type === "ArrayExpression" &&
    getNodeArrayProp(obj, "elements").some((el) => staticStringValue(el) === "test");
  if (!hasTestElem || !isNodeEnvExpr(argUnwrapped, bindings)) {
    return null;
  }
  return createFinding({
    rule: "no-test-detection-in-src",
    path: parsed.relPath,
    line,
    symbol: "['test'].includes(NODE_ENV)",
    message: "Production code must not branch on `NODE_ENV` matching `'test'`.",
  });
}

function checkSwitchOrIncludesNodeEnv(
  node: AstNode,
  parsed: ParsedSource,
  bindings: EnvBindings,
  line: number,
): Finding | null {
  if (
    node.type === "SwitchStatement" &&
    isNodeEnvExpr(getNodeProp(node, "discriminant"), bindings)
  ) {
    const hasTestCase = getNodeArrayProp(node, "cases").some(
      (c) => staticStringValue(getNodeProp(c, "test")) === "test",
    );
    return hasTestCase
      ? createFinding({
          rule: "no-test-detection-in-src",
          path: parsed.relPath,
          line,
          symbol: "switch(NODE_ENV)",
          message: "Production code must not switch on `NODE_ENV` for `'test'`.",
        })
      : null;
  }
  return node.type === "CallExpression"
    ? checkArrayIncludesNodeEnv(node, parsed, bindings, line)
    : null;
}

export function checkProdTestDetection(parsed: ParsedSource): readonly Finding[] {
  const bindings = collectEnvBindings(parsed.program);
  const findings: Finding[] = bindings.destructuredFindings.map((item) =>
    createFinding({
      rule: "no-test-detection-in-src",
      path: parsed.relPath,
      line: offsetToLine(parsed.lineStarts, item.line),
      symbol: item.symbol,
      message: `Production code must not destructure '${item.symbol}'.`,
    }),
  );

  for (const { spec, line } of collectModuleSpecifiers(parsed)) {
    if (/^(?:node:test|vitest)(?:\/|$)/.test(spec))
      findings.push(
        createFinding({
          rule: "no-test-detection-in-src",
          path: parsed.relPath,
          line,
          symbol: spec,
          message: "Production code must not load test runner " + spec,
        }),
      );
  }
  walkAst(parsed.program, (node) => {
    const line = offsetToLine(parsed.lineStarts, node.start ?? 0);
    const found =
      node.type === "MemberExpression"
        ? checkMemberTestEnv(node, parsed, bindings, line)
        : node.type === "BinaryExpression"
          ? checkNodeEnvTestBinary(node, parsed, bindings, line)
          : checkSwitchOrIncludesNodeEnv(node, parsed, bindings, line);
    if (found !== null) {
      findings.push(found);
    }
  });
  return findings;
}
