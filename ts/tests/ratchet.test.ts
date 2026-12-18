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

    const expired = evaluateCheck(repo, config, { todayIso: "2026-12-25" });
    expect(expired.ok).toBe(false);
    expect(expired.violations.some((v) => v.rule === "waiver-expired")).toBe(true);

    fs.writeFileSync(path.join(repo, "slop-guard.toml"), "[ts]\nmax_file_loc = 9999\n", "utf8");
    const protectedFail = evaluateCheck(repo, config, {
      baseRef: baseSha,
      todayIso: "2026-12-15",
      protectConfigs: true,
    });
    expect(protectedFail.ok).toBe(false);
    expect(protectedFail.violations.some((v) => v.rule === "protected-config-modified")).toBe(true);

    const protectedAllowed = evaluateCheck(repo, config, {
      baseRef: baseSha,
      todayIso: "2026-12-15",
      protectConfigs: true,
      allowConfigChanges: true,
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
  expect(evaluateCheck(repo).violations.map((f) => f.rule)).toContain("no-unapproved-test-skip");
});
