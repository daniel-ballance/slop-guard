/**
 * Runtime eval, Reflect, global-mutation, and dynamic-import checks for `checkEscapes`.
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
  unwrapParens,
  walkAst,
  type AstNode,
  type ParsedSource,
} from "../syntax.ts";
import {
  isEvalOrFunctionCallee,
  isGlobalObjectNode,
  isGlobalOrPrototypeMember,
  type EscapeAliases,
} from "./escapes-aliases.ts";

const GLOBAL_OBJECT_MUTATORS = new Set([
  "assign",
  "defineProperty",
  "defineProperties",
  "setPrototypeOf",
]);
const REFLECT_MUTATORS = new Set(["set", "defineProperty", "deleteProperty"]);
const STRING_TIMER_CALLS = new Set(["setTimeout", "setInterval"]);
const BANNED_BUILTIN_MODULES = new Set(["vm", "node:vm", "module", "node:module"]);

function evalFinding(relPath: string, line: number, symbol: string, message: string): Finding {
  return createFinding({
    rule: "no-dynamic-eval-outside-shims",
    path: relPath,
    line,
    symbol,
    message,
  });
}

function globalFinding(relPath: string, line: number, symbol: string, message: string): Finding {
  return createFinding({
    rule: "no-global-mutation-outside-shims",
    path: relPath,
    line,
    symbol,
    message,
  });
}

function unwrapIdentifierName(node: AstNode | null): string | null {
  if (node === null) {
    return null;
  }
  const unwrapped = unwrapExpr(node);
  return unwrapped.type === "Identifier" ? getStringProp(unwrapped, "name") : null;
}

function checkTimerAndWorkerEval(
  node: AstNode,
  innerCallee: AstNode,
  parsed: ParsedSource,
  line: number,
): Finding | null {
  const args = getNodeArrayProp(node, "arguments");
  const name = getStringProp(innerCallee, "name") ?? "";
  if (STRING_TIMER_CALLS.has(name) && staticStringValue(args[0] ?? null) !== null) {
    return evalFinding(
      parsed.relPath,
      line,
      `${name}(string)`,
      `Passing code string to '${name}()' is banned outside canonical shims.`,
    );
  }
  if (name !== "Worker" || args[1]?.type !== "ObjectExpression") {
    return null;
  }
  const hasEvalOpt = getNodeArrayProp(args[1], "properties").some((prop) => {
    const key = getNodeProp(prop, "key");
    const val = getNodeProp(prop, "value");
    return (
      (key !== null ? getStringProp(key, "name") : null) === "eval" &&
      val?.type === "Literal" &&
      val["value"] === true
    );
  });
  return hasEvalOpt
    ? evalFinding(
        parsed.relPath,
        line,
        "Worker({ eval: true })",
        "`new Worker(..., { eval: true })` is banned outside canonical shims.",
      )
    : null;
}

function checkReflectEvalCall(
  args: readonly AstNode[],
  prop: string | null,
  parsed: ParsedSource,
  aliases: EscapeAliases,
  line: number,
): Finding | null {
  if (
    prop === "construct" &&
    args[0] !== undefined &&
    isEvalOrFunctionCallee(args[0], aliases) !== null
  ) {
    return evalFinding(
      parsed.relPath,
      line,
      "Reflect.construct(Function)",
      "`Reflect.construct(Function, ...)` is banned outside canonical shims.",
    );
  }
  const secondLit = staticStringValue(args[1] ?? null);
  const isEvalLookup = secondLit === "eval" || secondLit === "Function";
  if (prop === "get" && isGlobalObjectNode(args[0] ?? null, aliases) && isEvalLookup) {
    return evalFinding(
      parsed.relPath,
      line,
      "Reflect.get(globalThis, eval)",
      "Reflectively fetching `eval`/`Function` from globalThis is banned outside shims.",
    );
  }
  return null;
}

function checkProcessBuiltinEval(
  args: readonly AstNode[],
  parsed: ParsedSource,
  line: number,
): Finding | null {
  const mod = staticStringValue(args[0] ?? null);
  if (mod === null || !BANNED_BUILTIN_MODULES.has(mod)) {
    return null;
  }
  return evalFinding(
    parsed.relPath,
    line,
    `process.getBuiltinModule(${mod})`,
    `Loading '${mod}' via process.getBuiltinModule is banned outside canonical shims.`,
  );
}

function checkMemberBuiltinEval(
  node: AstNode,
  innerCallee: AstNode,
  parsed: ParsedSource,
  aliases: EscapeAliases,
  line: number,
): Finding | null {
  const args = getNodeArrayProp(node, "arguments");
  const objRaw = getNodeProp(innerCallee, "object");
  const prop = staticMemberName(innerCallee);
  if (objRaw !== null && unwrapExpr(objRaw).type === "MetaProperty" && prop === "glob") {
    return createFinding({
      rule: "no-dynamic-import",
      path: parsed.relPath,
      line,
      symbol: "import.meta.glob",
      message: "`import.meta.glob()` dynamic glob import is banned outside bootstrap.",
    });
  }
  const objName = unwrapIdentifierName(objRaw);
  if (objName !== null && aliases.reflectAliases.has(objName)) {
    return checkReflectEvalCall(args, prop, parsed, aliases, line);
  }
  return objName === "process" && prop === "getBuiltinModule"
    ? checkProcessBuiltinEval(args, parsed, line)
    : null;
}

function checkReflectOrGlobalMutation(
  node: AstNode,
  innerCallee: AstNode,
  parsed: ParsedSource,
  aliases: EscapeAliases,
  line: number,
): Finding | null {
  const propName = staticMemberName(innerCallee);
  const objName = unwrapIdentifierName(getNodeProp(innerCallee, "object"));
  if (objName === null || propName === null) {
    return null;
  }
  if (aliases.reflectAliases.has(objName) && REFLECT_MUTATORS.has(propName)) {
    return globalFinding(
      parsed.relPath,
      line,
      `Reflect.${propName}`,
      `'Reflect.${propName}' mutation is banned outside canonical shims.`,
    );
  }
  const firstArg = getNodeArrayProp(node, "arguments")[0] ?? null;
  if (
    objName === "Object" &&
    GLOBAL_OBJECT_MUTATORS.has(propName) &&
    isGlobalObjectNode(firstArg, aliases)
  ) {
    return globalFinding(
      parsed.relPath,
      line,
      `Object.${propName}(globalThis)`,
      `Mutating globalThis via Object.${propName} is banned outside canonical shims.`,
    );
  }
  return null;
}

/**
 * Inspect CallExpression and NewExpression nodes for dynamic eval and global/Reflect mutation.
 */
export function checkCallAndNewNode(
  node: AstNode,
  parsed: ParsedSource,
  aliases: EscapeAliases,
): Finding | null {
  const callee = getNodeProp(node, "callee");
  if (callee === null) {
    return null;
  }
  const line = offsetToLine(parsed.lineStarts, node.start ?? 0);
  const dangerName = isEvalOrFunctionCallee(callee, aliases);
  if (dangerName !== null) {
    return evalFinding(
      parsed.relPath,
      line,
      dangerName,
      `Dynamic execution via '${dangerName}' is banned outside canonical shims.`,
    );
  }
  const innerCallee = unwrapExpr(callee);
  if (innerCallee.type === "Identifier") {
    return checkTimerAndWorkerEval(node, innerCallee, parsed, line);
  }
  if (innerCallee.type === "MemberExpression") {
    return (
      checkMemberBuiltinEval(node, innerCallee, parsed, aliases, line) ??
      checkReflectOrGlobalMutation(node, innerCallee, parsed, aliases, line)
    );
  }
  return null;
}

function containsGlobalMutationTarget(target: AstNode | null, aliases: EscapeAliases): boolean {
  if (target === null) {
    return false;
  }
  let found = false;
  walkAst(target, (child) => {
    if (!found && isGlobalOrPrototypeMember(child, aliases)) {
      found = true;
    }
  });
  return found;
}

/**
 * Inspect assignment, delete/update, and tagged-template eval/mutation nodes.
 */
export function checkGlobalWriteOrTemplateNode(
  node: AstNode,
  parsed: ParsedSource,
  aliases: EscapeAliases,
  line: number,
): Finding | null {
  const isAssignLike =
    node.type === "AssignmentExpression" ||
    node.type === "ForOfStatement" ||
    node.type === "ForInStatement";
  if (isAssignLike && containsGlobalMutationTarget(getNodeProp(node, "left"), aliases)) {
    return globalFinding(
      parsed.relPath,
      line,
      "global-assign",
      "Direct mutation of globalThis/window or built-in prototypes is banned outside shims.",
    );
  }
  const isDeleteOrUpdate =
    node.type === "UpdateExpression" ||
    (node.type === "UnaryExpression" && getStringProp(node, "operator") === "delete");
  if (isDeleteOrUpdate && isGlobalOrPrototypeMember(getNodeProp(node, "argument"), aliases)) {
    return globalFinding(
      parsed.relPath,
      line,
      "global-delete-or-update",
      "Deleting or updating properties on globalThis/window is banned outside shims.",
    );
  }
  if (node.type === "TaggedTemplateExpression") {
    const tag = getNodeProp(node, "tag");
    const hit = tag !== null ? isEvalOrFunctionCallee(unwrapParens(tag), aliases) : null;
    if (hit !== null) {
      return evalFinding(
        parsed.relPath,
        line,
        `${hit}\`...\``,
        `Tagged template dynamic execution via '${hit}' is banned outside shims.`,
      );
    }
  }
  return null;
}
