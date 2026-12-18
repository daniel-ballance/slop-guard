import { recordApproval } from "./policy-repo.ts";
import { createFinding, displayWidth } from "../src/findings.ts";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { evaluateCheck, GitTrustError, loadConfig } from "../src/index.ts";

const tempDirs: string[] = [];

function git(cwd: string, args: readonly string[]): string {
  return execFileSync("git", args, { cwd, encoding: "utf8" }).trim();
}

function initGitRepo(files: Readonly<Record<string, string>>): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "sg-ts-ratchet-"));
  tempDirs.push(dir);
  git(dir, ["init", "-q", "-b", "main"]);
  git(dir, ["config", "user.email", "test@example.com"]);
  git(dir, ["config", "user.name", "Test"]);
  for (const [rel, content] of Object.entries(files)) {
    const abs = path.join(dir, rel);
    fs.mkdirSync(path.dirname(abs), { recursive: true });
    fs.writeFileSync(abs, content, "utf8");
  }
  git(dir, ["add", "."]);
  git(dir, ["commit", "-q", "-m", "initial"]);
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

describe("git-base differential ratchet, strict git trust, and waivers", () => {
  it("grandfathers legacy debt, allows shrinkage and renames, blocks growth, and never grandfathers blocking errors", () => {
    const bigLegacy = Array.from(
      { length: 15 },
      (_, i) => `export const v${String(i)} = ${String(i)};`,
    ).join("\n");
    const repo = initGitRepo({
      "slop-guard.toml": "[ts]\nmax_file_loc = 10\n",
      "src/legacy.ts": `// old excuse\n${bigLegacy}\n`,
    });
    const baseSha = git(repo, ["rev-parse", "HEAD"]);

    git(repo, ["mv", "src/legacy.ts", "src/renamed.ts"]);
    const shrunk = Array.from(
      { length: 12 },
      (_, i) => `export const v${String(i)} = ${String(i)};`,
    ).join("\n");
    fs.writeFileSync(path.join(repo, "src/renamed.ts"), `// old excuse\n${shrunk}\n`, "utf8");
    const config = loadConfig(repo, baseSha);

    const passResult = evaluateCheck(repo, config, { baseRef: baseSha });
    expect(passResult.ok).toBe(true);
    expect(passResult.grandfatheredCount).toBe(2);

    const grown = Array.from(
      { length: 18 },
      (_, i) => `export const v${String(i)} = ${String(i)};`,
    ).join("\n");
    fs.writeFileSync(path.join(repo, "src/renamed.ts"), `// old excuse\n${grown}\n`, "utf8");
    const growResult = evaluateCheck(repo, config, { baseRef: baseSha });
    expect(growResult.ok).toBe(false);
    expect(growResult.violations.some((v) => v.rule === "max-file-loc")).toBe(true);

    fs.writeFileSync(path.join(repo, "src/.oxlintrc.json"), "{}\n", "utf8");
    const shadowResult = evaluateCheck(repo, config, { baseRef: baseSha });
    expect(shadowResult.violations.some((v) => v.rule === "no-shadow-tool-config")).toBe(true);
  });

  it("fails strictly on invalid --base and unrelated/missing merge-base", () => {
    const repo = initGitRepo({
      "slop-guard.toml": "[ts]\nmax_file_loc = 10\n",
      "src/app.ts": "export const a = 1;\n",
    });

    expect(() => loadConfig(repo, "nonexistent-ref-xyz")).toThrow(GitTrustError);
    expect(() => evaluateCheck(repo, loadConfig(repo), { baseRef: "nonexistent-ref-xyz" })).toThrow(
      GitTrustError,
    );

    git(repo, ["checkout", "-q", "--orphan", "unrelated"]);
    git(repo, ["commit", "-q", "--allow-empty", "-m", "orphan"]);
    expect(() => evaluateCheck(repo, loadConfig(repo), { baseRef: "main" })).toThrow(GitTrustError);
  });

  it("enforces waiver expiry, non-waivable blocking rules, and --protect-configs diff checks", () => {
    const repo = initGitRepo({
      "slop-guard.toml": "[ts]\n",
      "waivers.toml": [
        "[[waiver]]",
        'rule = "no-comments"',
        'path = "src/app.ts"',
        'reason = "Temporary migration waiver"',
        'expires = "2026-12-20"',
      ].join("\n"),
      "src/app.ts": "// waived comment\nexport const ok = 1;\n",
    });
    const baseSha = git(repo, ["rev-parse", "HEAD"]);
    const config = loadConfig(repo, baseSha);

    const active = evaluateCheck(repo, config, { todayIso: "2026-12-15" });
    expect(active.ok).toBe(true);
    expect(active.waivedCount).toBe(1);

    const lastDay = evaluateCheck(repo, config, { todayIso: "2026-12-19" });
    expect(lastDay.ok).toBe(true);

    for (const todayIso of ["2026-12-20", "2026-12-25"]) {
      const expired = evaluateCheck(repo, config, { todayIso });
      expect(expired.ok).toBe(false);
      expect(expired.violations.some((v) => v.rule === "waiver-expired")).toBe(true);
    }

    fs.writeFileSync(path.join(repo, "slop-guard.toml"), "[ts]\nmax_file_loc = 9999\n", "utf8");
    const protectedFail = evaluateCheck(repo, config, {
      baseRef: baseSha,
      todayIso: "2026-12-15",
      protectConfigs: true,
    });
    expect(protectedFail.ok).toBe(false);
    expect(protectedFail.violations.some((v) => v.rule === "protected-config-modified")).toBe(true);

    recordApproval(repo, baseSha);
    const protectedAllowed = evaluateCheck(repo, config, {
      baseRef: baseSha,
      todayIso: "2026-12-15",
      protectConfigs: true,
    });
    expect(protectedAllowed.ok).toBe(true);
  });

  it("supports differential ratcheting when invoked on a nested package subdirectory inside a parent git repo", () => {
    const repo = initGitRepo({
      "subpkg/slop-guard.toml": "[ts]\n",
      "subpkg/src/legacy.ts": "// legacy subdir comment\nexport const x = 1;\n",
    });
    const subRoot = path.join(repo, "subpkg");
    const baseSha = git(repo, ["rev-parse", "HEAD"]);
    const config = loadConfig(subRoot, baseSha);
    const res = evaluateCheck(subRoot, config, { baseRef: baseSha });
    expect(res.ok).toBe(true);
    expect(res.grandfatheredCount).toBe(1);
  });
});

it("keeps full comment identity and excludes waived debt from resolutions", () => {
  const prefix = "//" + "a".repeat(85);
  const repo = initGitRepo({
    "src/a.ts": prefix + "Z\nexport const a:any=1;",
    "waivers.toml":
      '[[waiver]]\nrule="no-any-outside-shims"\npath="src/a.ts"\nreason="legacy"\nexpires="2099-01-01"\n',
  });
  const check = () => evaluateCheck(repo, undefined, { baseRef: "HEAD" });
  expect(check()).toMatchObject({ waivedCount: 1, resolvedCount: 0, grandfatheredCount: 1 });
  fs.writeFileSync(path.join(repo, "src/a.ts"), prefix + "Y\nexport const a:any=1;");
  expect(check().violations[0]?.fingerprint).toMatch(/^[a-f0-9]{64}$/);
});
it("extends colliding digest prefixes for display", () => {
  const f = createFinding({ rule: "no-comments", path: "src/a.ts", line: 1, message: "comment" });
  expect(
    displayWidth([
      { ...f, fingerprint: "0".repeat(14) + "a" },
      { ...f, fingerprint: "0".repeat(14) + "b" },
    ]),
  ).toBe(15);
});
it("does not let conditionals pay for unconditional or renamed skips", () => {
  const prefix = 'import test from "node:test";';
  const repo = initGitRepo({
    "src/a.ts": "export {};",
    "tests/r.mjs": prefix + 'test("x",{skip:process.env.X},()=>{})',
  });
  for (const next of [
    'test("x",{skip:true},()=>{})',
    'test("y",{skip:process.env.X},()=>{})',
    'test("x",{todo:process.env.X},()=>{})',
  ]) {
    fs.writeFileSync(path.join(repo, "tests/r.mjs"), prefix + next);
    expect(
      evaluateCheck(repo, undefined, { baseRef: "HEAD" }).violations.map((v) => v.rule),
    ).toEqual(["no-unapproved-test-skip"]);
  }
});
it("catches test pattern filters in package scripts", () => {
  const repo = initGitRepo({ "src/a.ts": "export {};", "package.json": "{}" });
  fs.writeFileSync(
    path.join(repo, "package.json"),
    JSON.stringify({ scripts: { test: ["node --test ", "--test-", "skip-pattern=bad"].join("") } }),
  );
  const flag = ["--test", "name-pattern=good"].join("-");
  fs.writeFileSync(path.join(repo, "src/run.ts"), 'spawn("node", ["' + flag + '"]);');
  fs.mkdirSync(path.join(repo, "scripts"));
  fs.writeFileSync(path.join(repo, "scripts/check.sh"), "node --test " + flag);
  expect(
    evaluateCheck(repo)
      .violations.filter((f) => f.rule === "no-unapproved-test-skip")
      .map((f) => f.path),
  ).toEqual(["package.json", "scripts/check.sh", "src/run.ts"]);
});

it("always parses JS, requires explicit directory grants and leaves type errors to the project compiler", () => {
  const repo = initGitRepo({
    "slop-guard.toml": '[ts]\nallowed_js_paths=["src/exact","src/tool/","src/ok.cjs"]',
    "src/a.ts": "export {};",
    "src/ok.cjs": "module.exports=1;",
    "src/exact/a.ts": "export {};",
    "src/legacy.js": "export const x=1;",
    "src/tool/existing.js": "export const x=1;",
  });
  const check = () => evaluateCheck(repo, undefined, { baseRef: "HEAD" }).violations;
  const write = (f: string, body: string) => {
    const dest = path.join(repo, "src", f);
    fs.mkdirSync(path.dirname(dest), { recursive: true });
    fs.writeFileSync(dest, body);
  };
  write("legacy.js", "const ;");
  expect(check().map((f) => f.rule)).toContain("syntax-error");
  write("legacy.js", "eval('bad')");
  write("ok.cjs", "module.exports=1;");
  write("exact/nested.js", "export const x=1;");
  write("tool/new.js", "export const x=1;");
  const results = check();
  expect(
    results
      .filter((f) => f.rule === "no-untyped-js-in-src")
      .map((f) => f.path)
      .toSorted(),
  ).toEqual(["src/exact/nested.js", "src/tool/new.js"]);
  expect(results.map((f) => f.rule)).toContain("no-dynamic-eval-outside-shims");
  const typed = "// @ts-check\n/** @type {number} */\nexport const v=";
  write("tool/new.js", typed + '"bad";');
  expect(
    check().some((f) => f.path === "src/tool/new.js" && f.rule === "no-untyped-js-in-src"),
  ).toBe(false);
  write("tool/new.js", typed + "1;");
  expect(check().filter((f) => f.path === "src/tool/new.js")).toEqual([]);
});

it("verifies declared copies in each tree without exempting other rules", () => {
  const body = Array.from(
    { length: 12 },
    (_, i) => "export const field" + String(i) + ":any=1;",
  ).join("\n");
  const policy =
    '[ts]\n[[ts.generated_copies]]\nsource="src/a.ts"\ntargets=["src/copy.ts"]\nheader="// Generated from src/a.ts"';
  const repo = initGitRepo({
    "src/a.ts": body,
    "src/copy.ts": "// Generated from src/a.ts\n" + body,
    "slop-guard.toml": policy,
  });
  const full = evaluateCheck(repo);
  expect(full.violations.map((f) => f.rule)).not.toContain("no-duplicate-blocks");
  expect(
    full.violations.some((f) => f.path === "src/copy.ts" && f.rule === "no-any-outside-shims"),
  ).toBe(true);
  const check = () => evaluateCheck(repo, undefined, { baseRef: "HEAD" });
  expect(check().ok).toBe(true);
  fs.writeFileSync(path.join(repo, "src/copy.ts"), body);
  expect(check().violations.map((f) => f.rule)).toEqual(
    expect.arrayContaining(["generated-copy-mismatch", "no-duplicate-blocks"]),
  );
  fs.rmSync(path.join(repo, "src/copy.ts"));
  expect(check().violations.find((f) => f.rule === "generated-copy-mismatch")?.blocking).toBe(true);
});
it("checks even ignored build output when it is directly imported by production", () => {
  const repo = initGitRepo({
    "src/a.ts": "export {};",
    ".gitignore": "/dist/\n",
  });
  fs.mkdirSync(path.join(repo, "dist"));
  fs.writeFileSync(path.join(repo, "dist/a.js"), "eval('1')");
  fs.writeFileSync(path.join(repo, "src/a.ts"), 'import "../dist/a.js";');
  const findings = evaluateCheck(repo, undefined, { baseRef: "HEAD" }).violations;
  expect(findings.find((f) => f.rule === "layer-boundary-violation")?.blocking).toBe(true);
  expect(findings.map((f) => f.rule)).toContain("no-dynamic-eval-outside-shims");
});

it("checks directory JS grants statically in full and differential scans", () => {
  const root = initGitRepo({
    "slop-guard.toml": '[ts]\nallowed_js_paths=["src/"]',
    "src/existing.mjs": "// @ts-check\nexport const x=1;",
  });
  const target = "src/tool.mjs";
  const good =
    '// @ts-check\nimport {readFileSync} from "node:fs";import {x} from "./existing.mjs";\n/** Read any input. @returns {string} */\nexport function read(){return readFileSync(process.argv[x],"utf8");}';
  for (const [text, valid] of [
    [good, true],
    [good.slice(13), false],
    [good.replace("{string}", "{{x:{p:number},y:any[]}}"), false],
    ...["ignore", "expect-error", "nocheck"].map(
      (tag) => [good + "\n// @ts-" + tag, false] as const,
    ),
  ] as const) {
    fs.writeFileSync(path.join(root, target), text);
    for (const options of [{}, { baseRef: "HEAD" }])
      expect(
        evaluateCheck(root, undefined, options).violations.some(
          (f) => f.path === target && f.rule === "no-untyped-js-in-src",
        ),
      ).toBe(!valid);
  }
});

it("reads a hashbang as no comment and allows type-only JSDoc inside checked JS bodies", () => {
  const body =
    "/** @param {unknown[]} xs */\nexport function f(xs){\n  const n = /** @type {number} */ (xs[0]);\n  /** @type {string[]} */\n  const out = [];\n  return [n, out];\n}";
  const root = initGitRepo({
    "slop-guard.toml": '[ts]\nallowed_js_paths=["src/"]',
    "src/existing.mjs": "// @ts-check\nexport const x=1;",
  });
  const files = {
    "src/cli.mjs": "#!/usr/bin/env node\n// @ts-check\n" + body,
    "src/prose.mjs":
      "// @ts-check\nexport function g(){\n  /** @type {number} the count */\n  const n = 1;\n  /** explains */\n  return n;\n}",
    "src/unchecked.mjs": body,
    "src/plain.ts": "export function h(){\n  /** @type {number} */\n  const n = 1;\n  return n;\n}",
  };
  for (const [name, text] of Object.entries(files)) fs.writeFileSync(path.join(root, name), text);
  const rules = new Set(["no-comments", "no-untyped-js-in-src"]);
  for (const options of [{}, { baseRef: "HEAD" }])
    expect(
      evaluateCheck(root, undefined, options)
        .violations.filter((f) => rules.has(f.rule))
        .map((f) => f.rule + " " + f.path + ":" + String(f.line))
        .toSorted(),
    ).toEqual([
      "no-comments src/plain.ts:2",
      "no-comments src/prose.mjs:3",
      "no-comments src/prose.mjs:5",
      "no-comments src/unchecked.mjs:3",
      "no-comments src/unchecked.mjs:4",
      "no-untyped-js-in-src src/unchecked.mjs:1",
    ]);
});

it("ignores verified headers only and never exempts suppression directives", () => {
  const source = "export const x=1;";
  for (const header of ["// generated", "// @ts-ignore"]) {
    const root = initGitRepo({
      "src/a.ts": source,
      "src/b.ts": header + "\n" + source,
      "slop-guard.toml":
        '[ts]\n[[ts.generated_copies]]\nsource="src/a.ts"\ntargets=["src/b.ts"]\nheader="' +
        header +
        '"',
    });
    expect(evaluateCheck(root).violations.map((f) => f.rule)).toEqual(
      header.includes("ignore") ? ["no-inline-suppression"] : [],
    );
    fs.writeFileSync(path.join(root, "src/b.ts"), "// changed\n" + source);
    expect(evaluateCheck(root).violations.map((f) => f.rule)).toContain("no-comments");
  }
});

it("ignores runner filter documentation in production", () => {
  const root = initGitRepo({ "src/a.ts": 'export const HELP="Do not pass --test-only to CI";' });
  expect(evaluateCheck(root).violations).toEqual([]);
});

it("rejects unchecked JSDoc types while accepting a property named any", () => {
  const root = initGitRepo({
    "slop-guard.toml": '[ts]\nallowed_js_paths=["src/"]',
    "src/a.ts": "export {};",
  });
  const docs = [
    "@type {*}",
    "@type {Function}",
    '@type {{ a: "}" } & any}',
    "\n * @type\n * {any}\n ",
    "@augments {any}",
    "@type {{ any: string }}",
  ];
  for (const [i, doc] of docs.entries())
    fs.writeFileSync(
      path.join(root, `src/type${i}.js`),
      `// @ts-check\n/** ${doc} */\nexport const value = {};\n`,
    );
  for (const options of [{}, { baseRef: "HEAD" }])
    expect(
      evaluateCheck(root, undefined, options)
        .violations.filter((f) => f.rule === "no-untyped-js-in-src")
        .map((f) => f.path),
    ).toEqual([0, 1, 2, 3, 4].map((i) => `src/type${i}.js`));
});
