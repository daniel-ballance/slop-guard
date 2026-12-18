/**
 * Cross-file duplicated code block detection (`no-duplicate-blocks`).
 */

import { verifiedCopies } from "./generated-copies.ts";
import type { SlopGuardConfig } from "../config.ts";
import { createFinding, type Finding } from "../findings.ts";
import type { ParsedSource } from "../syntax.ts";

function isSubstantiveCodeLine(normalized: string, minLength: number): boolean {
  return (
    normalized.length >= minLength &&
    !/^(?:import|export\s+type|\/\*|\*|\/\/|\}|\{|\);?$)/.test(normalized)
  );
}

/**
 * Detect duplicated normalized code blocks across source files.
 */
export function checkDuplicateBlocks(
  parsedFiles: readonly ParsedSource[],
  config: SlopGuardConfig,
): readonly Finding[] {
  const windowSize = config.cloneWindowLines;
  const minLineLen = config.minCloneLineLength;
  const firstSeen = new Map<string, { readonly path: string; readonly line: number }>();
  const findings: Finding[] = [];
  const reportedBlocks = new Set<string>();

  const verified = verifiedCopies(parsedFiles, config.generatedCopies, findings);
  for (const parsed of parsedFiles) {
    if (verified.has(parsed.relPath)) continue;
    const cleanLines: { readonly text: string; readonly line: number }[] = [];
    for (let idx = 0; idx < parsed.lines.length; idx += 1) {
      const normalized = (parsed.lines[idx] ?? "").trim().replace(/\s+/g, " ");
      if (isSubstantiveCodeLine(normalized, minLineLen)) {
        cleanLines.push({ text: normalized, line: idx + 1 });
      }
    }
    for (let idx = 0; idx + windowSize <= cleanLines.length; idx += 1) {
      const slice = cleanLines.slice(idx, idx + windowSize);
      const signature = slice.map((item) => item.text).join("\n");
      const origin = firstSeen.get(signature);
      const currentLine = slice[0]?.line ?? 1;
      if (origin === undefined) {
        firstSeen.set(signature, { path: parsed.relPath, line: currentLine });
        continue;
      }
      const dedupeKey = `${parsed.relPath}:${String(currentLine)}`;
      if (!reportedBlocks.has(dedupeKey)) {
        reportedBlocks.add(dedupeKey);
        findings.push(
          createFinding({
            rule: "no-duplicate-blocks",
            path: parsed.relPath,
            line: currentLine,
            fingerprint: signature,
            message: `Duplicated ${String(windowSize)}-line block also found at ${origin.path}:${String(origin.line)}.`,
          }),
        );
      }
      idx += windowSize - 1;
    }
  }

  return findings;
}
