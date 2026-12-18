import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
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

export function compilerChecked(parsed: ParsedSource): boolean {
  const first = parsed.comments[0];
  if (
    first?.type !== "Line" ||
    first.value.trim() !== "@ts-check" ||
    !checkDirective(parsed, first.start)
  )
    return false;
  if (
    !parsed.comments.some(
      (c) =>
        c.type === "Block" &&
        /^\*[\s\S]*?@(?:param|returns?|type|satisfies|typedef)\s*\{/.test(c.value),
    )
  )
    return false;
  if (parsed.comments.some((c) => /@ts-(?:ignore|expect-error|nocheck)|\bany\b/.test(c.value)))
    return false;
  const cwd = fs.mkdtempSync(path.join(os.tmpdir(), "sg-checkjs-"));
  try {
    const compiler = path.resolve(
      path.dirname(fileURLToPath(import.meta.resolve("typescript/package.json"))),
      "bin/tsc",
    );
    const file = "input" + path.extname(parsed.relPath);
    fs.writeFileSync(path.join(cwd, file), parsed.text);
    const result = spawnSync(
      process.execPath,
      [
        compiler,
        "--ignoreConfig",
        "--allowJs",
        "--checkJs",
        "--noEmit",
        "--strict",
        "--skipLibCheck",
        "--target",
        "esnext",
        "--module",
        "nodenext",
        file,
      ],
      { cwd, stdio: "ignore", timeout: 15000 },
    );
    return result.status === 0;
  } catch {
    return false;
  } finally {
    fs.rmSync(cwd, { recursive: true, force: true });
  }
}
