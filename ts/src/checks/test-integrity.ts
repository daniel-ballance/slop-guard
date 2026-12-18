/**
 * Test-integrity and anti-gaming checks across `test_roots` (skips, focus, fails, suppressions, scraping).
 */

import { isUnderAny, type SlopGuardConfig } from "../config.ts";
import { createFinding, type Finding } from "../findings.ts";
import {
  getNodeArrayProp,
  getNodeProp,
  getStringProp,
  offsetToLine,
  staticStringValue,
  unwrapExpr,
  walkAst,
  type AstNode,
  type ParsedSource,
} from "../syntax.ts";
import {
  checkCallbackContextSkip,
  checkTaggedEachTemplate,
  isRunnerOrNamespaceChain,
} from "./test-integrity-callbacks.ts";
import {
  BANNED_TEST_MODIFIERS,
  collectMemberChainWithConsts,
  collectTestFileBindings,
  findBannedOptionInObject,
  looksLikeSourceScrapeArg,
  type TestFileBindings,
} from "./test-integrity-bindings.ts";

const DIRECT_SKIP_OR_FOCUS = new Set(["xit", "xtest", "xdescribe", "fit", "fdescribe"]);
const FS_READ_METHODS = new Set(["readFileSync", "readFile", "readdirSync", "readdir"]);
const TEST_SUPPRESSION_RE =
  /(?:@ts-(?:ignore|expect-error|nocheck)|(?:oxlint|eslint)-disable(?:-[a-z-]+)?|biome-ignore|(?:istanbul|v8|c8)\s+ignore)/i;

interface TestScanCtx {
  readonly parsed: ParsedSource;
  readonly bindings: TestFileBindings;
  readonly config: SlopGuardConfig;
  readonly findings: Finding[];
}

function checkRunnerOptionArg(
  arg: AstNode | undefined,
  runnerLabel: string,
  ctx: TestScanCtx,
  line: number,
): Finding | null {
  if (arg === undefined) {
    return null;
  }
  const directFlag = findBannedOptionInObject(arg);
  if (directFlag !== null) {
    return createFinding({
      rule: "no-unapproved-test-skip",
      path: ctx.parsed.relPath,
      line,
      symbol: `${runnerLabel}({ ${directFlag} })`,
      message: `Test option '${directFlag}' silences, isolates, or masks failing tests.`,
    });
  }
  const unwrapped = unwrapExpr(arg);
  if (unwrapped.type === "Identifier") {
    const varFlag = ctx.bindings.bannedOptionVars.get(getStringProp(unwrapped, "name") ?? "");
    if (varFlag !== undefined) {
      return createFinding({
        rule: "no-unapproved-test-skip",
        path: ctx.parsed.relPath,
        line,
        symbol: `${runnerLabel}({ ${varFlag} })`,
        message: `Test options variable enables banned option '${varFlag}'.`,
      });
    }
  }
  return null;
}

function checkSourceScrapeRead(
  methodName: string,
  firstArg: AstNode | null,
  ctx: TestScanCtx,
  line: number,
): void {
  if (
    !isUnderAny(ctx.parsed.relPath, ctx.config.guardrailsTestExemptPaths) &&
    FS_READ_METHODS.has(methodName) &&
    looksLikeSourceScrapeArg(firstArg, ctx.config, ctx.bindings.stringConsts)
  ) {
    ctx.findings.push(
      createFinding({
        rule: "no-source-scraping-tests",
        path: ctx.parsed.relPath,
        line,
        symbol: methodName,
        message: "Behavioral test reads production source files instead of testing behavior.",
      }),
    );
  }
}

function checkIdentifierCall(node: AstNode, name: string, ctx: TestScanCtx): void {
  const line = offsetToLine(ctx.parsed.lineStarts, node.start ?? 0);
  if (DIRECT_SKIP_OR_FOCUS.has(name)) {
    ctx.findings.push(
      createFinding({
        rule: "no-unapproved-test-skip",
        path: ctx.parsed.relPath,
        line,
        symbol: name,
        message: `Direct '${name}()' disables or isolates tests.`,
      }),
    );
    return;
  }
  const aliasedSkip = ctx.bindings.bannedCalleeAliases.get(name);
  if (aliasedSkip !== undefined) {
    ctx.findings.push(
      createFinding({
        rule: "no-unapproved-test-skip",
        path: ctx.parsed.relPath,
        line,
        symbol: aliasedSkip,
        message: `Aliased test modifier '${name}' (${aliasedSkip}) skips or inverts tests.`,
      }),
    );
    return;
  }
  const args = getNodeArrayProp(node, "arguments");
  if (ctx.bindings.runners.has(name)) {
    const optHit = checkRunnerOptionArg(args[1], name, ctx, line);
    if (optHit !== null) {
      ctx.findings.push(optHit);
    }
    checkCallbackContextSkip(args[1], ctx.parsed, ctx.findings);
    checkCallbackContextSkip(args[2], ctx.parsed, ctx.findings);
    return;
  }
  checkSourceScrapeRead(name, args[0] ?? null, ctx, line);
}

function isEmptyEachTableArg(arg: AstNode | undefined, bindings: TestFileBindings): boolean {
  const tableArg = arg !== undefined ? unwrapExpr(arg) : null;
  if (tableArg === null) {
    return false;
  }
  if (tableArg.type === "ArrayExpression") {
    return getNodeArrayProp(tableArg, "elements").length === 0;
  }
  return (
    tableArg.type === "Identifier" &&
    bindings.emptyArrays.has(getStringProp(tableArg, "name") ?? "")
  );
}

function checkRunnerMemberCall(
  node: AstNode,
  rootName: string,
  props: readonly string[],
  ctx: TestScanCtx,
): void {
  const line = offsetToLine(ctx.parsed.lineStarts, node.start ?? 0);
  const badMod = props.find((prop) => BANNED_TEST_MODIFIERS.has(prop));
  if (badMod !== undefined) {
    ctx.findings.push(
      createFinding({
        rule: "no-unapproved-test-skip",
        path: ctx.parsed.relPath,
        line,
        symbol: `${rootName}.${badMod}`,
        message: `Test modifier '.${badMod}' skips, focuses, or inverts test assertions.`,
      }),
    );
    return;
  }
  const args = getNodeArrayProp(node, "arguments");
  const lastProp = props[props.length - 1] ?? "";
  if (lastProp === "each" || lastProp === "for") {
    if (isEmptyEachTableArg(args[0], ctx.bindings)) {
      ctx.findings.push(
        createFinding({
          rule: "no-unapproved-test-skip",
          path: ctx.parsed.relPath,
          line,
          symbol: `${rootName}.${lastProp}([])`,
          message: `Empty '.${lastProp}([])' table causes zero tests to execute silently.`,
        }),
      );
    }
    return;
  }
  const optHit = checkRunnerOptionArg(args[1], `${rootName}.${lastProp}`, ctx, line);
  if (optHit !== null) {
    ctx.findings.push(optHit);
  }
  checkCallbackContextSkip(args[1], ctx.parsed, ctx.findings);
  checkCallbackContextSkip(args[2], ctx.parsed, ctx.findings);
}

function inspectMemberCallee(node: AstNode, memberNode: AstNode, ctx: TestScanCtx): void {
  const line = offsetToLine(ctx.parsed.lineStarts, node.start ?? 0);
  const chain = collectMemberChainWithConsts(memberNode, ctx.bindings.stringConsts);
  const lastProp = chain.props[chain.props.length - 1] ?? "";
  if (chain.root !== null && isRunnerOrNamespaceChain(chain.root, chain.props, ctx.bindings)) {
    checkRunnerMemberCall(node, chain.root, chain.props, ctx);
    return;
  }
  const firstArg = getNodeArrayProp(node, "arguments")[0] ?? null;
  if (chain.root === "vi" && lastProp === "stubEnv" && staticStringValue(firstArg) === "VITEST") {
    ctx.findings.push(
      createFinding({
        rule: "no-unapproved-test-skip",
        path: ctx.parsed.relPath,
        line,
        symbol: "vi.stubEnv(VITEST)",
        message: "Stubbing VITEST environment variable tampers with test isolation.",
      }),
    );
    return;
  }
  checkSourceScrapeRead(lastProp, firstArg, ctx, line);
}

function inspectCalleeExpr(node: AstNode, calleeExpr: AstNode, ctx: TestScanCtx): void {
  const unwrapped = unwrapExpr(calleeExpr);
  if (unwrapped.type === "SequenceExpression") {
    const exprs = getNodeArrayProp(unwrapped, "expressions");
    const last = exprs[exprs.length - 1];
    if (last !== undefined) {
      inspectCalleeExpr(node, last, ctx);
    }
    return;
  }
  if (unwrapped.type === "ConditionalExpression") {
    const cons = getNodeProp(unwrapped, "consequent");
    const alt = getNodeProp(unwrapped, "alternate");
    if (cons !== null) {
      inspectCalleeExpr(node, cons, ctx);
    }
    if (alt !== null) {
      inspectCalleeExpr(node, alt, ctx);
    }
    return;
  }
  if (unwrapped.type === "Identifier") {
    checkIdentifierCall(node, getStringProp(unwrapped, "name") ?? "", ctx);
  } else if (unwrapped.type === "MemberExpression") {
    inspectMemberCallee(node, unwrapped, ctx);
  }
}

/**
 * Inspect test files for skips, focused tests, fails, empty tables, suppressions, and source scraping.
 */
export function checkTestIntegrity(
  parsed: ParsedSource,
  config: SlopGuardConfig,
): readonly Finding[] {
  const bindings = collectTestFileBindings(parsed.program);
  const findings: Finding[] = [];
  const ctx: TestScanCtx = { parsed, bindings, config, findings };
  const exempt = isUnderAny(parsed.relPath, config.guardrailsTestExemptPaths);

  if (!exempt) {
    for (const comment of parsed.comments) {
      if (TEST_SUPPRESSION_RE.test(comment.value)) {
        findings.push(
          createFinding({
            rule: "no-inline-suppression",
            path: parsed.relPath,
            line: offsetToLine(parsed.lineStarts, comment.start),
            fingerprint: comment.type + ":" + comment.value.trim().replace(/\s+/g, " "),
            message: "Inline type/lint/coverage suppression directive is banned in tests.",
          }),
        );
      }
    }
  }

  walkAst(parsed.program, (node) => {
    if (node.type === "CallExpression") {
      const callee = getNodeProp(node, "callee");
      if (callee !== null) {
        inspectCalleeExpr(node, callee, ctx);
      }
      return;
    }
    if (node.type === "TaggedTemplateExpression") {
      checkTaggedEachTemplate(node, parsed, bindings, findings);
      return;
    }
    if (!exempt && node.type === "ImportDeclaration") {
      const spec = staticStringValue(getNodeProp(node, "source"));
      if (spec !== null && /\?raw\b/i.test(spec)) {
        findings.push(
          createFinding({
            rule: "no-source-scraping-tests",
            path: parsed.relPath,
            line: offsetToLine(parsed.lineStarts, node.start ?? 0),
            symbol: spec,
            message: "Importing production source via `?raw` is banned in behavioral tests.",
          }),
        );
      }
    }
  });
  return findings;
}
