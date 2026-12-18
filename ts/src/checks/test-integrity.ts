import path from "node:path";
import { isUnderAny, type SlopGuardConfig } from "../config.ts";
import { createFinding, type Finding } from "../findings.ts";
import {
  getNodeProp,
  getNodeArrayProp,
  offsetToLine,
  staticMemberName,
  staticStringValue,
  type AstNode,
  type ParsedSource,
} from "../syntax.ts";
import { bindingsFor, nameOf, type Bindings } from "./bindings.ts";
import { runnerChecks } from "./test-integrity-callbacks.ts";

const READS = new Set([
  "readFileSync",
  "readFile",
  "readdirSync",
  "readdir",
  "createReadStream",
  "fetch",
]);
const DATA = /\.(?:json|md|markdown|yaml|yml|toml|txt|csv|sql|css|svg|png|lock)$/i;
const SUPPRESSION =
  /(?:@ts-(?:ignore|expect-error|nocheck)|(?:oxlint|eslint)-disable(?:-[a-z-]+)?|biome-ignore|(?:istanbul|v8|c8)\s+ignore|Stryker\s+disable)/i;

function method(node: AstNode, b: Bindings) {
  const callee = getNodeProp(node, "callee");
  return callee
    ? (b.imported(callee, ["fs", "fs/promises"]) ?? staticMemberName(callee) ?? nameOf(callee))
    : "";
}

function argumentPath(expr: AstNode, b: Bindings, budget = { left: 128 }): string {
  if (--budget.left < 0) return "<unknown>";
  const v = b.value(expr);
  const literal = b.string(v);
  if (literal !== null) return literal;
  const next = (x: AstNode): string => argumentPath(x, b, budget);
  if (v["operator"] === "+") {
    const left = getNodeProp(v, "left");
    const right = getNodeProp(v, "right");
    if (left && right) return next(left) + next(right);
  }
  const obj = getNodeProp(v, "object");
  if (obj && ["pathname", "href"].includes(staticMemberName(v) ?? "")) return next(obj);
  if (v.type === "Identifier") return variablePath(v, b, next);
  return callPath(v, b, next);
}
function variablePath(v: AstNode, b: Bindings, next: (x: AstNode) => string) {
  const decl = b.declaration(v);
  const init = decl?.type === "VariableDeclarator" && getNodeProp(decl, "init");
  if (!init) return "<unknown>";
  const initial = next(init);
  return initial.startsWith("<temp>") ? "<unknown>" : initial;
}

function temporary(callee: AstNode | null, base: AstNode | null, op: string, b: Bindings) {
  const target = base ?? callee;
  const imported = target && b.imported(target, ["fs", "fs/promises", "os"]);
  const factory = base && imported === "default" ? op : imported;
  return factory === "mkdtempSync" || factory === "tmpdir";
}

function callPath(v: AstNode, b: Bindings, next: (x: AstNode) => string): string {
  const args = getNodeArrayProp(v, "arguments");
  const op = method(v, b);
  if (op === "join" || op === "resolve") return args.map(next).join("/");
  if (op === "URL" && args[0]) return next(args[0]);
  const callee = getNodeProp(v, "callee");
  const base = callee ? getNodeProp(callee, "object") : null;
  if (temporary(callee, base, op, b)) return "<temp>";
  if (base && op === "slice") return next(base) + "<unknown>";
  return "<unknown>";
}

function targetsSource(arg: AstNode, config: SlopGuardConfig, b: Bindings) {
  const raw = argumentPath(arg, b);
  const target = raw.split(/[#?]/, 1)[0] ?? "";
  let decoded = target;
  try {
    decoded = decodeURIComponent(target);
  } catch {
    return true;
  }
  const file = path.posix.normalize(decoded.replaceAll("\\", "/"));
  if (file.startsWith("<temp>/") || DATA.test(file)) return false;
  if (isUnderAny(file, config.testRoots)) return false;
  if (
    config.testRoots.some(
      (root) =>
        isUnderAny(root, config.sourceRoots) && ("/" + file + "/").includes("/" + root + "/"),
    )
  )
    return false;
  return config.sourceRoots.some((root) => ("/" + file + "/").includes("/" + root + "/"));
}

function scrape(node: AstNode, b: Bindings, config: SlopGuardConfig): string | null {
  if (node.type === "ImportDeclaration") {
    return textImport(node, b, config);
  }
  if (node.type !== "CallExpression") return null;
  const op = method(node, b);
  const [first, second] = getNodeArrayProp(node, "arguments");
  if (op === "execFileSync" && b.string(first ?? null) === "cat" && second) {
    return getNodeArrayProp(second, "elements").some((arg) => targetsSource(arg, config, b))
      ? op
      : null;
  }
  return first && READS.has(op) && targetsSource(first, config, b) ? op : null;
}

export function checkTestIntegrity(
  parsed: ParsedSource,
  config: SlopGuardConfig,
  production = false,
): readonly Finding[] {
  const b = bindingsFor(parsed.program);
  const findings = runnerChecks(parsed, b);
  if (isUnderAny(parsed.relPath, config.guardrailsTestExemptPaths)) return findings;
  const checked = production && !isUnderAny(parsed.relPath, config.shimPaths);
  for (const comment of checked ? [] : parsed.comments) {
    if (SUPPRESSION.test(comment.value)) {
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
  for (const node of b.parent.keys()) {
    const symbol = scrape(node, b, config);
    if (symbol)
      findings.push(
        createFinding({
          rule: "no-source-scraping-tests",
          path: parsed.relPath,
          line: offsetToLine(parsed.lineStarts, node.start ?? 0),
          symbol,
          message: "Behavioral test reads production source files instead of testing behavior.",
        }),
      );
  }
  return findings;
}

function textImport(node: AstNode, b: Bindings, config: SlopGuardConfig) {
  const spec = staticStringValue(getNodeProp(node, "source"));
  if (spec && /\?raw\b/i.test(spec)) return spec;
  const text = getNodeArrayProp(node, "attributes").some(
    (attr) => staticStringValue(getNodeProp(attr, "value")) === "text",
  );
  const source = getNodeProp(node, "source");
  return text && source && targetsSource(source, config, b) ? spec : null;
}
