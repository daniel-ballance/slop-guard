import { isUnderAny, normalizeRelPath, type SlopGuardConfig } from "../config.ts";
import { createFinding, type Finding } from "../findings.ts";
import type { ParsedSource } from "../syntax.ts";
import type { Edge, LocalImports } from "./local-imports.ts";
import { checkDomainImpureGlobals } from "./domain-globals.ts";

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

function matchesForbiddenPattern(edge: Edge, rawSpec: string, pattern: string): boolean {
  if (pattern === "node:") {
    return rawSpec.startsWith("node:") || isBareNodeBuiltin(rawSpec);
  }
  if (pattern.endsWith(":")) {
    return rawSpec.startsWith(pattern);
  }
  const normPat = normalizeRelPath(pattern);
  if (rawSpec === pattern || rawSpec.startsWith(`${pattern}/`)) {
    return true;
  }
  return edge.possible.some(
    (candidate) => candidate === normPat || candidate.startsWith(`${normPat}/`),
  );
}

function checkDomainModuleImports(
  parsed: ParsedSource,
  imports: readonly Edge[],
  config: SlopGuardConfig,
): readonly Finding[] {
  const allowedSet = new Set(config.domainAllowedImports);
  const findings: Finding[] = [];
  for (const edge of imports) {
    const { spec, line } = edge;
    const outside = edge.targets.some((p) => !isUnderAny(p, config.domainPaths));
    if (outside || (edge.local && !edge.trustedTarget && !edge.externalTargets.length)) {
      findings.push(
        createFinding({
          rule: "domain-purity",
          path: parsed.relPath,
          line,
          symbol: spec,
          message: `Domain module imported '${spec}' outside configured \`domain_paths\`.`,
        }),
      );
      continue;
    }
    const external = edge.local ? edge.externalTargets : [spec];
    const denied = external.find(
      (target) => !allowedSet.has(extractPackageRoot(target)) && !allowedSet.has(target),
    );
    if (denied !== undefined) {
      findings.push(
        createFinding({
          rule: "domain-purity",
          path: parsed.relPath,
          line,
          symbol: spec,
          message: `Domain module imported '${denied}', which is not in \`domain_allowed_imports\`.`,
        }),
      );
    }
  }
  return findings;
}

function checkForbiddenTargets(
  parsed: ParsedSource,
  imports: readonly Edge[],
  forbidPatterns: readonly string[],
  label: string,
): readonly Finding[] {
  const findings: Finding[] = [];
  for (const edge of imports) {
    const { spec, line } = edge;

    for (const forbidden of forbidPatterns) {
      if (
        [spec, ...edge.externalTargets].some((target) =>
          matchesForbiddenPattern(edge, target, forbidden),
        )
      ) {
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
  resolver: LocalImports,
): readonly Finding[] {
  const findings: Finding[] = [];
  const imports = resolver.edges(parsed);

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
