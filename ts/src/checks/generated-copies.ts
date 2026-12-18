import { isRecord, type ParsedSource } from "../syntax.ts";
import { createFinding, type Finding } from "../findings.ts";

export interface GeneratedCopy {
  readonly source: string;
  readonly targets: readonly string[];
  readonly header: string;
}

function sourcePath(item: unknown): item is string {
  return (
    typeof item === "string" &&
    !item.includes("\0") &&
    !item.includes("\\") &&
    !item.split("/").some((p) => !p || p === "." || p === "..") &&
    /\.[cm]?[jt]sx?$/.test(item)
  );
}

export function parseCopies(raw: unknown): GeneratedCopy[] {
  if (raw === undefined) return [];
  if (!Array.isArray(raw)) throw new Error("Expected [[ts.generated_copies]] declarations.");
  const copies: GeneratedCopy[] = [];
  const sources = new Set<string>();
  const all = new Set<string>();
  for (const entry of raw) {
    const { source, targets, header } = copyEntry(entry);
    sources.add(source);
    for (const target of targets) {
      if (all.has(target)) throw new Error("Duplicate generated target: " + target);
      all.add(target);
    }
    copies.push({ source, targets, header });
  }
  if ([...sources].some((s) => all.has(s)))
    throw new Error("Generated copies require independent source files.");
  return copies;
}

export function verifiedCopies(
  files: readonly ParsedSource[],
  declarations: readonly GeneratedCopy[],
  findings: Finding[],
): ReadonlyMap<string, string> {
  const contents = new Map(files.map((f) => [f.relPath, f.text]));
  const verified = new Map<string, string>();
  for (const { source, targets, header } of declarations) {
    const text = contents.get(source);
    for (const target of targets) {
      if (
        text !== undefined &&
        !text.includes("\uFFFD") &&
        contents.get(target) === (header ? header + "\n" : "") + text
      )
        verified.set(target, header);
      else
        findings.push(
          createFinding({
            rule: "generated-copy-mismatch",
            blocking: true,
            path: target,
            line: 1,
            symbol: source,
            message: "Missing, unscanned or stale generated copy of " + source + ".",
          }),
        );
    }
  }
  return verified;
}

function copyEntry(entry: unknown): GeneratedCopy {
  if (!isRecord(entry)) throw new Error("Expected generated copy table.");
  const { source, targets, header = "" } = entry;
  if (
    !sourcePath(source) ||
    !Array.isArray(targets) ||
    !targets.length ||
    !targets.every(sourcePath)
  )
    throw new Error("Generated copies require a source and target paths.");
  if (typeof header !== "string" || (header !== "" && !/^\/\/[^\r\n\u2028\u2029]+$/.test(header)))
    throw new Error("Expected a single generated header line.");
  return { source, targets, header };
}
