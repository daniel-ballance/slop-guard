import path from "node:path";
import fs from "node:fs";
import { JS_EXTENSIONS, TS_EXTENSIONS } from "../file-classify.ts";
import type { SlopGuardConfig } from "../config.ts";
import type { DiscoveredFiles } from "../files.ts";
import { createFinding, type Finding } from "../findings.ts";
import { parseSource, type ParsedSource } from "../syntax.ts";
import { LocalImports } from "./local-imports.ts";
import type { Manifest } from "./manifests.ts";

interface GraphInput {
  readonly config: SlopGuardConfig;
  readonly discovered: DiscoveredFiles;
  readonly inventory: readonly string[];
  readonly root?: string;
  readonly readText: (file: string) => string | null;
}

function parseFiles(files: Iterable<string>, read: GraphInput["readText"], findings: Finding[]) {
  const parsed = new Map<string, ParsedSource>();
  for (const file of files) {
    const text = read(file);
    if (text === null) continue;
    const source = parseSource(file, text);
    if (source.errors.length > 0) {
      findings.push(
        createFinding({
          rule: "syntax-error",
          path: file,
          line: 1,
          blocking: true,
          message: "oxc-parser failed: " + (source.errors[0] ?? "syntax error"),
        }),
      );
    } else parsed.set(file, source);
  }
  return parsed;
}

function code(file: string) {
  const ext = path.extname(file).toLowerCase();
  return TS_EXTENSIONS.has(ext) || JS_EXTENSIONS.has(ext) || ext === ".svelte";
}

function boundary(importer: string, line: number, target: string) {
  return createFinding({
    rule: "layer-boundary-violation",
    path: importer,
    line,
    blocking: true,
    symbol: target,
    message:
      "Production code reaches test-classified or unscanned module '" +
      target +
      "'. Move it into the production scan.",
  });
}

function treeFiles(inventory: readonly string[]) {
  const files = new Set(inventory);
  return (file: string) => files.has(file);
}
function extraFiles(root: string) {
  const base = fs.realpathSync(root);
  const cache = new Map<string, boolean>();
  return (file: string) => {
    const prior = cache.get(file);
    if (prior !== undefined) return prior;
    const full = path.resolve(base, file);
    if (
      file.includes("\0") ||
      file.split("/").includes(".git") ||
      !full.startsWith(base + path.sep)
    )
      return false;
    let exists = false;
    try {
      const stat = fs.lstatSync(full, { throwIfNoEntry: false });
      exists = Boolean(stat?.isFile() || stat?.isSymbolicLink());
    } catch {
      cache.set(file, false);
      return false;
    }
    cache.set(file, exists);
    return exists;
  };
}

function rawDeclaration(config: SlopGuardConfig, spec: string, target: string) {
  return (
    /\.d\.[cm]?ts\?raw$/.test(spec) &&
    /\.d\.[cm]?ts$/.test(target) &&
    config.excludePaths.includes(target) &&
    config.protectedPaths.includes(target)
  );
}

export function productionGraph(
  input: GraphInput,
  policy: readonly Manifest[],
  list: readonly Manifest[],
  findings: Finding[],
) {
  const { discovered, readText, inventory } = input;
  const regular = new Set([
    ...discovered.sourceTsFiles,
    ...discovered.allowedJsFiles,
    ...discovered.sourceJsFiles,
  ]);
  const tests = new Set(discovered.testFiles);
  const all = new Set([...regular, ...tests]);
  const parsed = parseFiles(all, readText, findings);
  const resolver = new LocalImports(
    new Set([...all, ...inventory.filter(code)]),
    policy,
    list,
    input.root ? extraFiles(input.root) : treeFiles(inventory),
  );
  const production = new Set(regular);

  function reach(importer: string, line: number, target: string) {
    if (regular.has(target)) return;
    findings.push(boundary(importer, line, target));
    if (production.has(target)) return;
    production.add(target);
    if (!tests.has(target)) {
      const extra = parseFiles([target], readText, findings).get(target);
      if (extra) parsed.set(target, extra);
    }
  }

  for (const [target, file] of resolver.entries()) {
    if (target === ".." || target.startsWith("../")) findings.push(boundary(file, 1, target));
    else reach(file, 1, target);
  }
  const sources: ParsedSource[] = [];
  for (const file of production) {
    const source = parsed.get(file);
    if (!source) continue;
    sources.push(source);
    for (const edge of resolver.edges(source)) {
      const escape = edge.possible.find((p) => p === ".." || p.startsWith("../"));
      if (escape) findings.push(boundary(file, edge.line, escape));
      for (const target of edge.targets)
        if (!rawDeclaration(input.config, edge.spec, target)) reach(file, edge.line, target);
    }
  }
  return {
    resolver,
    production,
    sources,
    all: [...parsed.values()],
    tests: [...parsed.values()].filter((p) => tests.has(p.relPath)),
  };
}
