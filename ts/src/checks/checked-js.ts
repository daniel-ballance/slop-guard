import type { ParsedSource } from "../syntax.ts";

export function checkDirective(parsed: ParsedSource, start: number): boolean {
  return (
    /\.[cm]?jsx?$/i.test(parsed.relPath) &&
    parsed.text
      .slice(0, start)
      .replace(/^#![^\n]*\n/, "")
      .trim() === ""
  );
}

function hasAnyType(doc: string) {
  for (const tag of doc.matchAll(
    /@(?:arg(?:ument)?|param|prop(?:erty)?|returns?|type(?:def)?|satisfies|template|this|extends|implements|throws?|yields?|enum)\s*\{/g,
  )) {
    const start = tag.index + tag[0].length;
    let depth = 1;
    for (let end = start; end < doc.length; end++) {
      if (doc[end] === "{") depth++;
      if (doc[end] === "}" && --depth === 0) {
        if (/\bany\b/.test(doc.slice(start, end))) return true;
        break;
      }
    }
  }
  return false;
}

export function checkedJs(parsed: ParsedSource): boolean {
  const first = parsed.comments[0];
  return (
    first?.type === "Line" &&
    first.value.trim() === "@ts-check" &&
    checkDirective(parsed, first.start) &&
    !parsed.comments.some(
      (c) =>
        /@ts-(?:ignore|expect-error|nocheck)\b/.test(c.value) ||
        (c.type === "Block" && c.value.startsWith("*") && hasAnyType(c.value)),
    )
  );
}
