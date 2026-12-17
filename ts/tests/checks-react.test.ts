import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { parseConfigText, scanWorkingTree } from "../src/index.ts";

const tempDirs: string[] = [];

function makeTempRepo(files: Readonly<Record<string, string>>): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "sg-ts-react-"));
  tempDirs.push(dir);
  for (const [rel, content] of Object.entries(files)) {
    const abs = path.join(dir, rel);
    fs.mkdirSync(path.dirname(abs), { recursive: true });
    fs.writeFileSync(abs, content, "utf8");
  }
  return dir;
}

afterEach(() => {
  while (tempDirs.length > 0) {
    const dir = tempDirs.pop();
    if (dir !== undefined) {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  }
});

describe("optional React guardrails", () => {
  it("does not run React rules when react = false", () => {
    const repo = makeTempRepo({
      "src/ui/View.tsx": [
        "import { useEffect } from 'react';",
        "export function View() {",
        "  useEffect(() => {}, []);",
        "  return <div dangerouslySetInnerHTML={{ __html: 'x' }} />;",
        "}",
      ].join("\n"),
    });
    const config = parseConfigText("[ts]\nreact = false\n", { repoRoot: repo });
    const report = scanWorkingTree(repo, config);

    expect(report.findings.some((f) => f.rule === "no-raw-use-effect")).toBe(false);
    expect(report.findings.some((f) => f.rule === "no-dangerously-set-inner-html")).toBe(false);
  });

  it("catches direct, aliased, namespace, bracket, and destructured effect calls without false positives on unrelated objects", () => {
    const repo = makeTempRepo({
      "src/ui/BadEffects.tsx": [
        "import React, { useEffect as fx, useLayoutEffect, useInsertionEffect } from 'react';",
        "const { useEffect: destructuredEffect } = React;",
        "export function BadEffects({ store }: { store: { useEffect: () => void } }) {",
        "  fx(() => {}, []);",
        "  useLayoutEffect(() => {}, []);",
        "  useInsertionEffect(() => {}, []);",
        "  React.useEffect(() => {}, []);",
        "  React['useEffect'](() => {}, []);",
        "  destructuredEffect(() => {}, []);",
        "  store.useEffect();",
        "  return <main />;",
        "}",
      ].join("\n"),
      "src/ui/hooks/useFocusTrap.ts": [
        "import { useEffect } from 'react';",
        "export function useFocusTrap(): void { useEffect(() => {}, []); }",
      ].join("\n"),
    });

    const config = parseConfigText(
      '[ts]\nreact = true\nui_paths = ["src/ui"]\nhooks_paths = ["src/ui/hooks"]\n',
      { repoRoot: repo },
    );
    const report = scanWorkingTree(repo, config);
    const effectFindings = report.findings.filter((f) => f.rule === "no-raw-use-effect");

    expect(effectFindings).toHaveLength(6);
    expect(effectFindings.some((f) => f.line === 10)).toBe(false);
    expect(effectFindings.some((f) => f.path === "src/ui/hooks/useFocusTrap.ts")).toBe(false);
  });

  it("enforces hooks file budget, raw HTML sinks, JSX comments, index keys, manual memo, UI layer boundaries, and React.lazy", () => {
    const repo = makeTempRepo({
      "src/ui/Widget.tsx": [
        "import React, { useMemo, createElement } from 'react';",
        "import fs from 'node:fs';",
        "const LazyPanel = React.lazy(() => import('./LazyPanel.tsx'));",
        "export function Widget({ items, el }: { items: readonly { id: string }[]; el: HTMLElement }) {",
        "  const count = useMemo(() => items.length, [items]);",
        "  el.innerHTML = '<b>x</b>';",
        "  el.insertAdjacentHTML('beforeend', '<i>y</i>');",
        "  const created = createElement('div', { dangerouslySetInnerHTML: { __html: 'z' } });",
        "  return (",
        "    <section {...{ dangerouslySetInnerHTML: { __html: 'w' } }}>",
        "      {/* jsx comment */}",
        "      {items.map((item, idx) => <span key={idx}>{item.id}</span>)}",
        "      {items.map((item, pos) => <span key={`row-${String(pos)}`}>{item.id}</span>)}",
        "      {items.map((item) => <span key={item.id}>{item.id}</span>)}",
        "      <LazyPanel />",
        "      {count}{created}{String(Boolean(fs))}",
        "    </section>",
        "  );",
        "}",
      ].join("\n"),
      "src/ui/LazyPanel.tsx": "export default function LazyPanel() { return <div />; }\n",
      "src/ui/hooks/h1.ts": "export const h1 = 1;\n",
      "src/ui/hooks/h2.ts": "export const h2 = 2;\n",
    });

    const config = parseConfigText(
      [
        "[ts]",
        "react = true",
        "react_compiler = true",
        'ui_paths = ["src/ui"]',
        'hooks_paths = ["src/ui/hooks"]',
        "max_hooks_files = 1",
      ].join("\n"),
      { repoRoot: repo },
    );
    const report = scanWorkingTree(repo, config);
    const byRule = (rule: string) => report.findings.filter((f) => f.rule === rule);

    expect(byRule("no-manual-memo-with-compiler")).toHaveLength(1);
    expect(byRule("no-dangerously-set-inner-html")).toHaveLength(4);
    expect(byRule("no-jsx-inline-comment")).toHaveLength(1);
    expect(byRule("no-array-index-key")).toHaveLength(2);
    expect(byRule("hooks-budget-exceeded")).toHaveLength(1);
    expect(byRule("layer-boundary-violation")).toHaveLength(1);
    expect(byRule("no-dynamic-import")).toHaveLength(0);
  });
});
