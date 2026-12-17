/**
 * Line-preserving TypeScript `<script lang="ts">` extraction for Svelte single-file components.
 */

const HTML_COMMENT_RE = /<!--[\s\S]*?-->/g;
const SVELTE_SCRIPT_RE = /<script\b([^>]*)>([\s\S]*?)<\/script>/gi;
const TS_LANG_ATTR_RE =
  /\blang\s*=\s*(?:"(?:ts|typescript)"|'(?:ts|typescript)'|(?:ts|typescript)(?=[\s/>]|$))/i;

function maskNonNewlines(segment: string): string {
  return segment.replace(/[^\r\n]/g, " ");
}

/**
 * Return true when a Svelte file contains at least one `<script lang="ts">` block outside HTML comments.
 */
export function hasSvelteTypeScript(source: string): boolean {
  const withoutHtmlComments = source.replace(HTML_COMMENT_RE, maskNonNewlines);
  for (const match of withoutHtmlComments.matchAll(SVELTE_SCRIPT_RE)) {
    if (TS_LANG_ATTR_RE.test(match[1] ?? "")) {
      return true;
    }
  }
  return false;
}

/**
 * Return true when `relPath` is a `.svelte` file whose contents include a `<script lang="ts">` block.
 */
export function isSvelteTypeScriptFile(
  relPath: string,
  readText?: (p: string) => string | null,
): boolean {
  if (!relPath.toLowerCase().endsWith(".svelte") || readText === undefined) {
    return false;
  }
  const text = readText(relPath);
  return text !== null && hasSvelteTypeScript(text);
}

/**
 * Extract `<script lang="ts">` blocks from a Svelte file while preserving exact line numbers and offsets.
 */
export function extractSvelteTypeScript(source: string): string | null {
  const withoutHtmlComments = source.replace(HTML_COMMENT_RE, maskNonNewlines);
  let foundTsScript = false;
  let cursor = 0;
  const parts: string[] = [];

  for (const match of withoutHtmlComments.matchAll(SVELTE_SCRIPT_RE)) {
    const fullMatch = match[0];
    const attrs = match[1] ?? "";
    const body = match[2] ?? "";
    const matchIndex = match.index ?? 0;
    if (!TS_LANG_ATTR_RE.test(attrs)) {
      continue;
    }
    foundTsScript = true;
    const openTagLen = fullMatch.indexOf(">") + 1;
    const bodyStart = matchIndex + openTagLen;
    const bodyEnd = bodyStart + body.length;
    parts.push(maskNonNewlines(source.slice(cursor, bodyStart)));
    parts.push(source.slice(bodyStart, bodyEnd));
    cursor = bodyEnd;
  }

  if (!foundTsScript) {
    return null;
  }
  parts.push(maskNonNewlines(source.slice(cursor)));
  return parts.join("");
}
