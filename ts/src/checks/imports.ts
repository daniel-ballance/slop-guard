/**
 * Domain import allowlist, pure ambient-global delegation, and architectural layer boundaries.
 */

import path from "node:path";
import { isUnderAny, normalizeRelPath, type SlopGuardConfig } from "../config.ts";
import { createFinding, type Finding } from "../findings.ts";
import {
  getNodeProp,
  offsetToLine,
  staticStringValue,
  walkAst,
  type ParsedSource,
} from "../syntax.ts";
import { checkDomainImpureGlobals } from "./domain-globals.ts";

interface SpecifierRef {
  readonly spec: string;
  readonly line: number;
}

const NODE_BUILTIN_MODULES = new Set([
  "assert",
  "async_hooks",
  "buffer",
  "child_process",
  "cluster",
  "console",
  "constants",
  "crypto",
  "dgram",
  "diagnostics_channel",
  "dns",
  "domain",
  "events",
  "fs",
  "http",
  "http2",
  "https",
  "inspector",
  "module",
  "net",
  "os",
  "path",
  "perf_hooks",
  "process",
  "punycode",
  "querystring",
  "readline",
  "repl",
  "sqlite",
  "stream",
  "string_decoder",
  "sys",
  "test",
  "timers",
  "tls",
  "trace_events",
  "tty",
  "url",
  "util",
  "v8",
  "vm",
  "wasi",
  "worker_threads",
  "zlib",
]);

function extractPackageRoot(specifier: string): string {
  if (specifier.startsWith("node:")) {
    return specifier;
  }
  if (specifier.startsWith("@")) {
    const [scope, name] = specifier.split("/");
    return name !== undefined ? `${scope}/${name}` : specifier;
  }
  return specifier.split("/")[0] ?? specifier;
}

function isBareNodeBuiltin(specifier: string): boolean {
  const root = specifier.split("/")[0] ?? "";
  return NODE_BUILTIN_MODULES.has(root);
}

function resolveImportTarget(importerRelPath: string, specifier: string): string {
  if (specifier.startsWith(".")) {
    const importerDir = path.posix.dirname(normalizeRelPath(importerRelPath));
    return normalizeRelPath(path.posix.normalize(path.posix.join(importerDir, specifier)));
  }
  if (specifier.startsWith("@/")) {
    return normalizeRelPath(`src/${specifier.slice(2)}`);
  }
  if (specifier.startsWith("#")) {
    return normalizeRelPath(`src/${specifier.slice(1)}`);
  }
  return specifier;
}

function collectModuleSpecifiers(parsed: ParsedSource): readonly SpecifierRef[] {
  const results: SpecifierRef[] = [];
  walkAst(parsed.program, (node) => {
    const line = offsetToLine(parsed.lineStarts, node.start ?? 0);
    if (
      node.type === "ImportDeclaration" ||
      node.type === "ExportNamedDeclaration" ||
      node.type === "ExportAllDeclaration" ||
      node.type === "ImportExpression"
    ) {
      const spec = staticStringValue(getNodeProp(node, "source"));
      if (spec !== null) {
        results.push({ spec, line });
      }
      return;
    }
    if (node.type === "TSImportEqualsDeclaration") {
      const ref = getNodeProp(node, "moduleReference");
      const spec =
        ref?.type === "TSExternalModuleReference"
          ? staticStringValue(getNodeProp(ref, "expression"))
          : null;
      if (spec !== null) {
        results.push({ spec, line });
      }
    }
  });
  return results;
}

function matchesForbiddenPattern(
  resolvedTarget: string,
  rawSpec: string,
  pattern: string,
): boolean {
  if (pattern === "node:") {
    return rawSpec.startsWith("node:") || isBareNodeBuiltin(rawSpec);
  }
  if (pattern.endsWith(":")) {
    return rawSpec.startsWith(pattern);
  }
  const normPat = normalizeRelPath(pattern);
  return (
    rawSpec === pattern ||
    rawSpec.startsWith(`${pattern}/`) ||
    resolvedTarget === normPat ||
    resolvedTarget.startsWith(`${normPat}/`)
  );
}

function checkDomainModuleImports(
  parsed: ParsedSource,
  imports: readonly SpecifierRef[],
  config: SlopGuardConfig,
): readonly Finding[] {
  const allowedSet = new Set(config.domainAllowedImports);
  const findings: Finding[] = [];
  for (const { spec, line } of imports) {
    if (spec.startsWith(".")) {
      const resolved = resolveImportTarget(parsed.relPath, spec);
      if (!isUnderAny(resolved, config.domainPaths)) {
        findings.push(
          createFinding({
            rule: "domain-purity",
            path: parsed.relPath,
            line,
            symbol: spec,
            message: `Domain module imported '${spec}' outside configured \`domain_paths\`.`,
          }),
        );
      }
      continue;
    }
    const pkgRoot = extractPackageRoot(spec);
    if (!allowedSet.has(pkgRoot) && !allowedSet.has(spec)) {
      findings.push(
        createFinding({
          rule: "domain-purity",
          path: parsed.relPath,
          line,
          symbol: spec,
          message: `Domain module imported '${spec}', which is not in \`domain_allowed_imports\`.`,
        }),
      );
    }
  }
  return findings;
}

function checkForbiddenTargets(
  parsed: ParsedSource,
  imports: readonly SpecifierRef[],
  forbidPatterns: readonly string[],
  label: string,
): readonly Finding[] {
  const findings: Finding[] = [];
  for (const { spec, line } of imports) {
    const resolved = resolveImportTarget(parsed.relPath, spec);
    for (const forbidden of forbidPatterns) {
      if (matchesForbiddenPattern(resolved, spec, forbidden)) {
        findings.push(
          createFinding({
            rule: "layer-boundary-violation",
            path: parsed.relPath,
            line,
            symbol: `${label}:${spec}`,
            message: `Layer '${label}' forbids importing '${spec}' (matches '${forbidden}').`,
          }),
        );
      }
    }
  }
  return findings;
}

/**
 * Enforce domain purity (imports + ambient globals) and layer boundary rules.
 */
export function checkImportsAndLayers(
  parsed: ParsedSource,
  config: SlopGuardConfig,
): readonly Finding[] {
  const findings: Finding[] = [];
  const imports = collectModuleSpecifiers(parsed);

  if (config.testRoots.length > 0) {
    findings.push(
      ...checkForbiddenTargets(parsed, imports, config.testRoots, "no-src-imports-tests"),
    );
  }
  if (isUnderAny(parsed.relPath, config.domainPaths)) {
    findings.push(...checkDomainModuleImports(parsed, imports, config));
    findings.push(...checkDomainImpureGlobals(parsed));
  }
  if (config.react && isUnderAny(parsed.relPath, config.uiPaths)) {
    findings.push(
      ...checkForbiddenTargets(parsed, imports, config.uiForbiddenImports, "browser-ui"),
    );
  }
  for (const rule of config.layerRules) {
    if (isUnderAny(parsed.relPath, rule.from)) {
      findings.push(...checkForbiddenTargets(parsed, imports, rule.forbid, rule.name));
    }
  }
  return findings;
}
