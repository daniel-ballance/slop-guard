import path from "node:path";
import { gitShowOptionalAtCommit } from "../git.ts";
import { isRecord } from "../syntax.ts";

function readParents(text: string, file: string): string[] {
  const strings = /"(?:\\.|[^"\\])*"/g;
  const tokens = new RegExp(strings.source + "|//[^\\r\\n]*|/\\*[\\s\\S]*?\\*/", "g");
  const commentsRemoved = text.replace(tokens, (token) => (token.startsWith("/") ? " " : token));
  const json = commentsRemoved.replace(
    new RegExp(strings.source + "|,(?=\\s*[}\\]])", "g"),
    (token) => (token === "," ? "" : token),
  );
  const parsed: unknown = JSON.parse(json.trim());
  const parents = isRecord(parsed) ? parsed["extends"] : undefined;
  const result: string[] = [];
  for (const entry of Array.isArray(parents) ? parents : [parents]) {
    if (typeof entry !== "string" || !/^\.\.?[\\/]/.test(entry)) continue;
    const parent = path.posix.join(path.posix.dirname(file), entry.replaceAll("\\", "/"));
    if (parent === ".." || parent.startsWith("../"))
      throw new Error(`tsconfig extends outside repository: ${file} -> ${entry}`);
    result.push(parent);
  }
  return result;
}

/**
 * Follow relative extends in trusted JSONC, protecting higher-priority resolution candidates too.
 */
export function protectExtends(
  root: string,
  commit: string,
  files: readonly string[],
  paths: readonly string[],
): ReadonlySet<string> {
  const available = new Set(files);
  const protectedPaths = new Set(paths);
  const queue = files.filter(
    (file) =>
      /^tsconfig.*\.json$/i.test(path.posix.basename(file)) &&
      paths.some((prefix) => file === prefix || file.startsWith(prefix + "/")),
  );
  const seen = new Set<string>();
  for (const file of queue) {
    if (seen.has(file)) continue;
    seen.add(file);
    const text = gitShowOptionalAtCommit(root, commit, file);
    if (text === null) continue;
    for (const parent of readParents(text, file)) {
      const candidates = parent.endsWith(".json")
        ? [parent]
        : [parent, parent + ".json", parent + "/tsconfig.json"];
      for (const candidate of candidates) {
        protectedPaths.add(candidate);
        if (available.has(candidate)) {
          queue.push(candidate);
          break;
        }
      }
    }
  }
  return protectedPaths;
}
