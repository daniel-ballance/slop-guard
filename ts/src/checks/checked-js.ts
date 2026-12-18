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
  const types = doc
    .replace(/^[ \t]*\*[ \t]?/gm, "")
    .replace(/"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`/g, '""');
  for (const tag of types.matchAll(
    /@(?:arg(?:ument)?|param|prop(?:erty)?|returns?|type(?:def)?|satisfies|template|this|extends|augments|implements|throws?|yields?|enum)\s*\{/g,
  )) {
    const start = tag.index + tag[0].length;
    let depth = 1;
    for (let end = start; end < types.length; end++) {
      if (types[end] === "{") depth++;
      if (types[end] === "}" && --depth === 0) {
        const expression = types
          .slice(start, end)
          .replace(/([{,;]\s*)(?:any|Function)\s*\??\s*:/g, "$1key:");
        if (/\b(?:any|Function)\b|\*/.test(expression)) return true;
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
