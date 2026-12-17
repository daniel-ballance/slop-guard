/**
 * Tests for ancestor pnpm workspace lockfile resolution and Svelte `<script lang="ts">` scanning.
 */

import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { loadConfig } from "../src/config.ts";
import { evaluateCheck } from "../src/ratchet.ts";
import { scanWorkingTree } from "../src/scan.ts";
import { extractSvelteTypeScript, hasSvelteTypeScript } from "../src/svelte.ts";

const tempDirs: string[] = [];

function makeTempProject(files: Record<string, string>): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "slop-guard-ts-svelte-"));
  tempDirs.push(dir);
  for (const [relPath, content] of Object.entries(files)) {
    const abs = path.join(dir, relPath);
    fs.mkdirSync(path.dirname(abs), { recursive: true });
    fs.writeFileSync(abs, content, "utf8");
  }
  return dir;
}

function git(cwd: string, args: string[]): void {
  execFileSync("git", args, { cwd, stdio: ["ignore", "pipe", "pipe"] });
}

afterEach(() => {
  for (const dir of tempDirs.splice(0)) {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

describe("Svelte <script lang='ts'> support", () => {
  it("extracts TS scripts with exact line numbers while ignoring HTML comments and plain JS scripts", () => {
    const source = [
      "<!-- <script lang='ts'>const ignored: any = 1;</script> -->",
      '<script module lang="ts">',
      "  export const LABEL = 'ok';",
      "</script>",
      '<script lang="ts">',
      "  const value: any = 42;",
      "</script>",
      "<p>{value}</p>",
    ].join("\n");

    expect(hasSvelteTypeScript(source)).toBe(true);
    const extracted = extractSvelteTypeScript(source);
    expect(extracted).not.toBeNull();
    const lines = (extracted ?? "").split("\n");
    expect(lines[2]).toContain("export const LABEL = 'ok';");
    expect(lines[5]).toContain("const value: any = 42;");
    expect(lines[0]?.trim()).toBe("");
    expect(lines[7]?.trim()).toBe("");

    expect(hasSvelteTypeScript("<script>let x = 1;</script><p>{x}</p>")).toBe(false);
    expect(extractSvelteTypeScript("<p>markup only</p>")).toBeNull();

    const genericSvelte = [
      '<script lang="ts" generics="C extends Record<string, unknown>">',
      "  export const ok = true;",
      "</script>",
      "<p>{ok}</p>",
    ].join("\n");
    expect(hasSvelteTypeScript(genericSvelte)).toBe(true);
    const extractedGeneric = extractSvelteTypeScript(genericSvelte);
    expect(extractedGeneric?.split("\n")[1]).toContain("export const ok = true;");
    expect(extractedGeneric).not.toContain('">');
  });

  it("scans Svelte 5 TS components cleanly and catches comments, any, and casts with exact line numbers", () => {
    const root = makeTempProject({
      "package.json": JSON.stringify({ name: "svelte-app" }),
      "src/Clean.svelte": [
        '<script lang="ts">',
        "  interface Props {",
        "    title: string;",
        "  }",
        "  let { title }: Props = $props();",
        "  let count = $state(0);",
        "  const doubled = $derived(count * 2);",
        "  function increment(): void {",
        "    count += 1;",
        "  }",
        "</script>",
        "<!-- HTML template comment is fine -->",
        "<button onclick={increment}>{title}: {doubled}</button>",
        "<style>",
        "  /* CSS comment is fine */",
        "  button { color: inherit; }",
        "</style>",
      ].join("\n"),
      "src/Bad.svelte": [
        '<script lang="ts">',
        "  // inline script comment",
        "  export function bad(x: any): number {",
        "    return (x as unknown as number)!;",
        "  }",
        "</script>",
        "<p>bad</p>",
      ].join("\n"),
      "src/PlainJs.svelte": "<script>export let x = 1;</script><p>{x}</p>\n",
    });

    const config = loadConfig(root);
    const report = scanWorkingTree(root, config, "2026-06-01");
    expect(report.unsupportedFiles).toEqual(["src/PlainJs.svelte"]);
    expect(report.sourceFileCount).toBe(2);

    const badFindings = report.findings.filter((f) => f.path === "src/Bad.svelte");
    expect(badFindings.some((f) => f.rule === "no-comments" && f.line === 2)).toBe(true);
    expect(badFindings.some((f) => f.rule === "no-any-outside-shims" && f.line === 3)).toBe(true);
    expect(badFindings.some((f) => f.rule === "no-unsafe-cast-outside-shims" && f.line === 4)).toBe(
      true,
    );
    expect(
      badFindings.some((f) => f.rule === "no-non-null-assertion-outside-shims" && f.line === 4),
    ).toBe(true);
    expect(report.findings.filter((f) => f.path === "src/Clean.svelte")).toEqual([]);
  });
});

describe("ancestor pnpm workspace lockfile resolution", () => {
  it("resolves shim retirement versions from an ancestor pnpm-lock.yaml both on disk and under --base", () => {
    const wsRoot = makeTempProject({
      "pnpm-workspace.yaml": "packages:\n  - packages/web\n",
      "pnpm-lock.yaml": [
        "lockfileVersion: '9.0'",
        "importers:",
        "  packages/web:",
        "    dependencies:",
        "      svelte:",
        "        specifier: ^5.2.0",
        "        version: 5.2.0",
      ].join("\n"),
      "packages/web/package.json": JSON.stringify({ name: "@demo/web" }),
      "packages/web/slop-guard.toml": [
        "[ts]",
        'source_roots = ["src"]',
        'shim_paths = ["src/_shims"]',
      ].join("\n"),
      "packages/web/src/App.svelte": '<script lang="ts">\n  export const ok = 1;\n</script>\n',
      "packages/web/src/_shims/index.ts": 'export { patchSvelte } from "./svelte-fix.ts";\n',
      "packages/web/src/_shims/svelte-fix.ts": [
        "/**",
        " * SHIM(svelte): workaround for old transition edge case.",
        " * Remove when: svelte >= 5.1.0",
        " */",
        "export function patchSvelte(): number {",
        "  return 1;",
        "}",
      ].join("\n"),
    });

    git(wsRoot, ["init", "-b", "main"]);
    git(wsRoot, ["config", "user.email", "dev@example.com"]);
    git(wsRoot, ["config", "user.name", "Dev"]);
    git(wsRoot, ["add", "."]);
    git(wsRoot, ["commit", "-m", "chore: workspace base"]);

    const webDir = path.join(wsRoot, "packages/web");
    const cfg = loadConfig(webDir, "main");
    const diskReport = scanWorkingTree(webDir, cfg, "2026-06-01");
    expect(diskReport.findings.some((f) => f.rule === "shim-retirement-due" && f.blocking)).toBe(
      true,
    );

    const diffRes = evaluateCheck(webDir, cfg, { baseRef: "main", todayIso: "2026-06-01" });
    expect(diffRes.ok).toBe(false);
    expect(diffRes.violations.some((f) => f.rule === "shim-retirement-due" && f.blocking)).toBe(
      true,
    );
  });
});
