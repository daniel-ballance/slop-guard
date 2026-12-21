import fs from "node:fs";
import path from "node:path";
import { type AstNode, getNodeProp, walkAst, offsetToLine, parseSource } from "./syntax.ts";
import type { Plan } from "./verification-plan.ts";

function count(raw?: string) {
  if (!raw || !/^\d+$/.test(raw) || !Number.isSafeInteger(Number(raw)))
    throw new Error("Invalid LCOV count.");
  return Number(raw);
}

function record(lines: string[]) {
  const hits = new Map<number, number>();
  const decisions = new Map<string, { n: number; taken: number }>();
  for (const line of lines) {
    if (line.startsWith("DA:")) {
      const [number, value] = line.slice(3).split(",");
      const n = count(number);
      if (!n || hits.has(n)) throw new Error("Invalid or repeated DA record " + line);
      hits.set(n, count(value));
    } else if (line.startsWith("BRDA:")) {
      const [number, block, branch, taken] = line.slice(5).split(",");
      const id = JSON.stringify([number, block, branch]);
      if (!block || !branch || decisions.has(id))
        throw new Error("Invalid or repeated BRDA record " + line);
      decisions.set(id, { n: count(number), taken: taken === "-" ? 0 : count(taken) });
    }
  }
  return { hits, decisions };
}

function localSource(file: string) {
  return fs.statSync(file, { throwIfNoEntry: false })?.isFile() && fs.realpathSync(file) === file;
}

function files(root: string, report: string) {
  const result = new Map<string, string[]>();
  let current: string[] | undefined;
  for (const line of report.split(/\r?\n/)) {
    if (line.startsWith("SF:")) {
      const file = path.resolve(root, line.slice(3));
      const name = path.relative(root, file).split(path.sep).join("/");
      if (current || name.startsWith("../") || result.has(name) || !localSource(file))
        throw new Error("Invalid or duplicate LCOV source " + name);
      current = [];
      result.set(name, current);
    } else if (line === "end_of_record") {
      if (!current) throw new Error("Unexpected LCOV terminator.");
      current = undefined;
    } else current?.push(line);
  }
  if (current) throw new Error("Truncated LCOV record.");
  return result;
}

const executable = new Set([
  "ReturnStatement",
  "ThrowStatement",
  "ExpressionStatement",
  "IfStatement",
  "VariableDeclarator",
  "WhileStatement",
  "SwitchStatement",
]);

function statementSpan(node: AstNode, starts: readonly number[], hits: Map<number, number>) {
  if (node.start === undefined || !executable.has(node.type)) return null;
  const variable = node.type === "VariableDeclarator";
  const init = variable ? getNodeProp(node, "init") : node;
  if (!init) return null;
  const start = offsetToLine(starts, node.start);
  const rhs = offsetToLine(starts, init.start ?? node.start);
  const counter = hits.has(start) ? start : rhs;
  const simple =
    variable || ["ReturnStatement", "ThrowStatement", "ExpressionStatement"].includes(node.type);
  const end = simple ? offsetToLine(starts, node.end ?? node.start) : start;
  return { start, end, counter };
}

function statements(file: string, added: (n: number) => boolean, hits: Map<number, number>) {
  const source = parseSource(file, fs.readFileSync(file, "utf8"));
  const missing = new Set<number>();
  const mapped = new Set<number>();
  walkAst(source.program, (node) => {
    const span = statementSpan(node, source.lineStarts, hits);
    if (!span) return;
    const { start, end, counter } = span;
    if (added(start) && !hits.has(counter)) missing.add(start);
    if (added(counter) || !hits.has(counter)) return;
    for (let n = start; n <= end; n++) {
      if (added(n) && !hits.has(n)) {
        mapped.add(counter);
        break;
      }
    }
  });
  return { unmeasured: [...missing], statement_lines: [...mapped] };
}

function coverageLines(
  root: string,
  sources: Map<string, string[]>,
  plan: Plan,
  production?: ReadonlySet<string>,
) {
  if (!plan.full || Object.keys(plan.lines).length || !production?.size) return plan.lines;
  const candidates = [...sources].filter(([name]) => production.has(name));
  for (const [name, data] of candidates.toSorted(([a], [b]) => a.localeCompare(b))) {
    const { hits, decisions } = record(data);
    if (plan.gates.includes("branches") && !decisions.size) continue;
    const lines = fs.readFileSync(path.join(root, name), "utf8").split(/\r?\n/);
    for (const [n, executions] of hits)
      if (executions && lines[n - 1]?.trim()) return { [name]: [[n, n] as [number, number]] };
  }
  throw new Error(
    "First-edit coverage needs a positive LCOV counter on a production line. Emit relative SF paths, DA counts and any required BRDA data even on a clean diff.",
  );
}

export function changedCoverage(
  root: string,
  report: string,
  plan: Plan,
  errors: string[],
  production?: ReadonlySet<string>,
) {
  const sources = files(root, report);
  const summary: Record<string, unknown> = {};
  const branches = plan.gates.includes("branches");
  const lines = coverageLines(root, sources, plan, production);
  for (const [name, spans] of Object.entries(lines)) {
    const { hits, decisions } = record(sources.get(name) ?? []);
    const added = (n: number) => spans.some(([start, end]) => n >= start && n <= end);
    const { unmeasured, statement_lines } = statements(path.join(root, name), added, hits);
    const applies = (n: number) => added(n) || statement_lines.includes(n);
    const measured = [...hits.keys()].filter(applies);
    const missed = measured.filter((n) => hits.get(n) === 0);
    const uncovered = [
      ...new Set([...decisions.values()].filter((d) => applies(d.n) && !d.taken).map((d) => d.n)),
    ];
    summary[name] = { measured, statement_lines, missed, missed_branches: uncovered, unmeasured };
    if (measured.length && unmeasured.length)
      errors.push(
        name + " has no LCOV counters for changed statements on " + unmeasured.join(", "),
      );
    if (!measured.length)
      errors.push(name + " has no LCOV data for changed lines. Instrument this source.");
    if (missed.length)
      errors.push(
        name + " lines " + missed.join(", ") + " have zero executions. Add a focused test.",
      );
    if (branches && !decisions.size)
      errors.push(name + " has no branch data. Enable branch instrumentation.");
    if (branches && uncovered.length)
      errors.push(name + " lines " + uncovered.join(", ") + " have untested decisions.");
  }
  return summary;
}
