import path from "node:path";
import type { SlopGuardConfig } from "../config.ts";
import { createFinding, type Finding } from "../findings.ts";
import { isRecord } from "../syntax.ts";
import { filters } from "./test-integrity-callbacks.ts";

export interface Manifest {
  readonly dir: string;
  readonly file: string;
  readonly data: Record<string, unknown>;
}

export function manifests(
  config: SlopGuardConfig,
  read: (name: string) => string | null,
): Manifest[] {
  const result: Manifest[] = [];
  for (const file of new Set([
    "package.json",
    "tsconfig.json",
    ...config.allowedToolConfigs,
    ...config.protectedPaths,
  ])) {
    if (
      !/(?:^|\/)(?:package|tsconfig[^/]*)\.json$/.test(file) ||
      file.includes("..") ||
      path.isAbsolute(file)
    )
      continue;
    const text = read(file);
    if (!text) continue;
    try {
      const json = text
        .replace(/"(?:\\.|[^"\\])*"|\/\/[^\n]*|\/\*[\s\S]*?\*\//g, (m) =>
          m.startsWith("/") ? " " : m,
        )
        .replace(/,\s*(?=[}\]])/g, "");
      const data: unknown = JSON.parse(json);
      if (isRecord(data)) result.push({ dir: path.posix.dirname(file), file, data });
    } catch {
      continue;
    }
  }
  return result;
}

export function scriptFilters(
  list: readonly Manifest[],
  config: SlopGuardConfig,
  read: (file: string) => string | null,
): Finding[] {
  const findings: Finding[] = [];
  for (const { file, data } of list) {
    const scripts = data["scripts"];
    if (!isRecord(scripts)) continue;
    for (const [name, cmd] of Object.entries(scripts)) {
      if (typeof cmd === "string" && filters(cmd))
        findings.push(
          createFinding({
            rule: "no-unapproved-test-skip",
            path: file,
            line: 1,
            symbol: name,
            fingerprint: cmd,
            message: "Package script filters the Node test inventory.",
          }),
        );
    }
  }
  for (const file of config.protectedPaths) {
    if (!/\.(?:sh|bash)$/.test(file)) continue;
    const script = read(file);
    if (!script) continue;
    for (const [index, line] of script.split("\n").entries()) {
      if (!line.trimStart().startsWith("#") && filters(line))
        findings.push(
          createFinding({
            rule: "no-unapproved-test-skip",
            path: file,
            line: index + 1,
            symbol: "runner filter",
            fingerprint: line.trim(),
            message: "Protected script filters the Node test inventory.",
          }),
        );
    }
  }
  return findings;
}
