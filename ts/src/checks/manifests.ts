import { APPROVAL_FILE } from "../approval-record.ts";
import path from "node:path";
import type { SlopGuardConfig } from "../config.ts";
import { createFinding, type Finding } from "../findings.ts";
import { isRecord } from "../syntax.ts";
import { filters } from "./test-integrity-callbacks.ts";

export interface Manifest {
  readonly dir: string;
  readonly scope: string;
  readonly file: string;
  readonly data: Record<string, unknown>;
}

type Reader = (name: string) => string | null;

function parseManifest(text: string) {
  try {
    const json = text
      .replace(/"(?:\\.|[^"\\])*"|\/\/[^\r\n]*|\/\*[\s\S]*?\*\//g, (token) =>
        token.startsWith("/") ? " " : token,
      )
      .replace(/"(?:\\.|[^"\\])*"|,(?=\s*[}\]])/g, (token) => (token === "," ? "" : token));
    const data: unknown = JSON.parse(json.trim());
    return isRecord(data) ? data : null;
  } catch {
    return null;
  }
}

function parents(m: Manifest) {
  const value = m.data["extends"];
  const result: string[] = [];
  for (const entry of Array.isArray(value) ? value : [value]) {
    if (typeof entry !== "string" || !/^\.\.?[\\/]/.test(entry)) continue;
    const file = path.posix.join(m.dir, entry.replaceAll("\\", "/"));
    if (file.startsWith("../") || file === ".." || file.includes("\0")) continue;
    if (file.endsWith(".json")) result.push(file);
    else result.push(file, file + ".json", file + "/tsconfig.json");
  }
  return result;
}

export function manifests(config: SlopGuardConfig, read: Reader): Manifest[] {
  const result: Manifest[] = [];
  const keys = new Set([
    "package.json",
    "tsconfig.json",
    ...config.allowedToolConfigs,
    ...config.protectedPaths,
  ]);
  const queue = [...keys]
    .filter(
      (f) =>
        /(?:^|\/)(?:package|tsconfig[^/]*)\.json$/.test(f) &&
        !f.split("/").includes("..") &&
        !path.isAbsolute(f),
    )
    .map((file) => ({ file, scope: path.posix.dirname(file) }));
  const seen = new Set<string>();
  for (const { file, scope } of queue) {
    const id = scope + "\0" + file;
    if (file === APPROVAL_FILE || seen.has(id)) continue;
    seen.add(id);
    const text = read(file);
    if (!text) continue;
    const data = parseManifest(text);
    if (!data) continue;
    const m = { file, scope, dir: path.posix.dirname(file), data };
    result.push(m);
    if (path.posix.basename(file) !== "package.json")
      for (const parent of parents(m)) queue.push({ file: parent, scope });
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
