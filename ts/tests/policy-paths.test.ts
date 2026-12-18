import { recordApproval } from "./policy-repo.ts";
import { readApproval } from "../src/approval-record.ts";
import { commitReader } from "../src/git-snapshot.ts";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, expect, it, vi } from "vitest";
import { evaluateCheck, loadConfig, runDoctor, scanWorkingTree } from "../src/index.ts";

const dirs: string[] = [];
function put(root: string, files: Record<string, string>) {
  for (const [file, text] of Object.entries(files)) {
    const dest = path.join(root, file);
    fs.mkdirSync(path.dirname(dest), { recursive: true });
    fs.writeFileSync(dest, text);
  }
}
function git(root: string, ...args: string[]) {
  execFileSync("git", ["-c", "user.email=test@example.org", "-c", "user.name=Test", ...args], {
    cwd: root,
  });
}
function repo(files: Record<string, string> = {}) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "sg-policy-paths-"));
  dirs.push(dir);
  git(dir, "init", "-q");
  put(dir, { "src/a.ts": "export const a=1;", ...files });
  git(dir, "add", "-f", ".");
  git(dir, "commit", "-qm", "base");
  return dir;
}
afterEach(() => {
  for (const dir of dirs.splice(0)) fs.rmSync(dir, { force: true, recursive: true });
});

it.each([
  ["extra_allowed_tool_configs", "../../x"],
  ["allowed_tool_configs", "/package.json"],
  ["extra_protected_paths", "rules.json"],
  ["extra_protected_paths", "sub/../rules.json"],
  ["protected_paths", "scripts/*"],
  ["source_roots", "."],
  ["test_roots", "./"],
  ["allowed_ambient_paths", "missing.d.ts"],
  ["allowed_js_paths", "missing.js"],
  ["guardrails_test_exempt_paths", "test/missing.ts"],
  ["extra_allowed_tool_configs", "scripts/config.json"],
  ["source_roots", "C:/x"],
  ["test_roots", ""],
  ["source_roots", "src/**"],
])("rejects invalid %s value %s against the trusted tree", (key, value) => {
  const root = repo({ "slop-guard.toml": `[ts]\n${key}=[${JSON.stringify(value)}]` });
  expect(() => loadConfig(root)).toThrow(key);
  put(root, { "rules.json": "{}", "scripts/config.json": "{}" });
  expect(() => loadConfig(root, "HEAD")).toThrow(JSON.stringify(value));
});

it("follows local tsconfig extends arrays, extensionless chains and cycles and protects gate directories", () => {
  const root = repo({
    "package.json": '{"workspaces":["packages/*"]}',
    "packages/a/package.json": "{}",
    "packages/a/src/index.ts": "export const b=2;",
    "packages/a/tsconfig.json": '{// compiler\n"extends":["../../rules","../../shared.json",],}',
    "shared.json": "{}",
    "rules.json": '{"extends":"./strict.json"}',
    "strict.json": '{"extends":"./rules.json"}',
    "slop-guard.toml": '[ts]\nprotected_paths=[]\nextra_protected_paths=["./scripts/"]',
    "scripts/check.sh": "exit 1",
    "scripts/helper.sh": "exit 1",
  });
  put(root, {
    "strict.json": "{}",
    "shared.json": '{"strict":false}',
    "scripts/helper.sh": "exit 0",
    "packages/a/package.json": '{"scripts":{}}',
  });
  const result = evaluateCheck(root, undefined, { baseRef: "HEAD", protectConfigs: true });
  expect(result.violations.map((f) => f.path)).toEqual([
    "packages/a/package.json",
    "scripts/helper.sh",
    "shared.json",
    "strict.json",
  ]);
  recordApproval(root);
  expect(
    evaluateCheck(root, undefined, {
      baseRef: "HEAD",
      protectConfigs: true,
    }).configChangesAllowed,
  ).toEqual(result.violations.map((f) => f.path));
});
it("protects ancestors including previously absent parents of default gate files", () => {
  const root = repo({ "other/check.sh": "exit 0" });
  fs.symlinkSync("other", path.join(root, "scripts"));
  const result = evaluateCheck(root, undefined, { baseRef: "HEAD", protectConfigs: true });
  expect(result.violations).toContainEqual(
    expect.objectContaining({ path: "scripts", rule: "protected-config-modified" }),
  );
});
it("finds declared npm members and multi-segment globs identically on disk and at base", () => {
  const root = repo({
    "package.json": '{"workspaces":{"packages":["packages/*/*"]}}',
    "packages/org/member/package.json": "{}",
    "packages/org/member/src/code.ts": "export const a=1;",
    "outside/src/code.ts": "export const b=2;",
  });
  const member = path.join(root, "packages/org/member");
  expect(runDoctor(member).ancestorPolicyRoot).toBe(root);
  expect(runDoctor(path.join(root, "outside")).ancestorPolicyRoot).toBeNull();
  expect(runDoctor(root).workspaceMembers).toEqual(["packages/org/member"]);
  expect(loadConfig(root, "HEAD").sourceRoots).toEqual(["packages/org/member/src", "src"]);
  expect(scanWorkingTree(root, loadConfig(root)).findings).toEqual([]);
});

it.each(["test", "tests", "__tests__", "new-folder", "packages/a/test"])(
  "requires approval to grant inferred test privileges in %s",
  (dir) => {
    const root = repo({
      "package.json": '{"workspaces":["packages/*"]}',
      "packages/a/package.json": "{}",
      "packages/a/src/a.ts": "export const a=1;",
    });
    put(root, { [dir + "/hidden.test.ts"]: 'import test from "node:test";test.skip("a",()=>{});' });
    for (const attemptApproval of [false, true]) {
      if (attemptApproval) recordApproval(root);
      const result = evaluateCheck(root, undefined, { baseRef: "HEAD" });
      const approvedTest = attemptApproval && dir !== "new-folder";
      const message = expect.stringContaining("reviewed policy");
      const failure = approvedTest
        ? { rule: "no-unapproved-test-skip", blocking: false }
        : {
            rule: "missing-src-tree",
            blocking: true,
            message,
          };
      expect(result.violations).toContainEqual(
        expect.objectContaining({ ...failure, path: dir + "/hidden.test.ts" }),
      );
      expect(result.configChangesAllowed.includes(dir + "/")).toBe(approvedTest);
    }
  },
);

it("does not lose a second test directory or grant privileges when another directory exists", () => {
  const root = repo({ "test/other.ts": "export {};" });
  put(root, { "tests/hidden.ts": "export const a:any=1;" });
  const result = evaluateCheck(root, undefined, { baseRef: "HEAD" });
  expect(result.violations.map((f) => f.path)).toContain("tests/hidden.ts");
  put(root, { "slop-guard.toml": '[ts]\ntest_roots=["tests","test"]' });
  recordApproval(root);
  expect(evaluateCheck(root, undefined, { baseRef: "HEAD" }).ok).toBe(true);
});

it("keeps tracked ignored files visible outside explicit exclusions, including literal backslashes on Linux", () => {
  const root = repo({
    ".gitignore": "dist/\nnode_modules/\n.venv/\n",
    "slop-guard.toml": '[ts]\nexclude_paths=["src/hidden"]',
  });
  const files = [
    "dist/ignore.ts",
    "src/node_modules/b.ts",
    "src/hidden/ignore.ts",
    "scripts/.venv/package.json",
  ];
  if (path.sep === "/") files.push("src/h\\ide.ts");
  for (const file of files)
    put(root, { [file]: file.endsWith(".ts") ? "export const x:any=1;" : "{}" });
  git(root, "add", "-f", ".");
  git(root, "commit", "-qm", "changes");
  const hits = evaluateCheck(root, undefined, { baseRef: "HEAD^" }).violations.map(
    (f) => f.rule + ":" + f.path,
  );
  expect(hits).toEqual(
    expect.arrayContaining([
      "tracked-gitignored-file:dist/ignore.ts",
      "tracked-gitignored-file:src/node_modules/b.ts",
      "no-shadow-tool-config:scripts/.venv/package.json",
      ...files
        .filter((f) => f.startsWith("src/") && !f.startsWith("src/hidden/"))
        .map((f) => "no-any-outside-shims:" + f),
    ]),
  );
});

it.each(["venv", ".venv", "node_modules", "dist"])(
  "keeps tracked %s inputs visible after pruning ignored directories",
  (name) => {
    const root = repo({ ".gitignore": name + "/\n" });
    const dir = "src/" + name;
    put(root, {
      [dir + "/lib/package.json"]: "{}",
      [dir + "/lib/file.ts"]: "export const x:any=1;",
    });
    expect(scanWorkingTree(root, loadConfig(root)).findings).toEqual([]);
    fs.writeFileSync(path.join(root, ".gitignore"), "");
    if (name !== "dist") git(root, "add", "-f", dir + "/lib/file.ts");
    expect(scanWorkingTree(root, loadConfig(root)).findings.map((f) => f.rule)).toEqual(
      expect.arrayContaining(["no-shadow-tool-config", "no-any-outside-shims"]),
    );
  },
);

it("detects real embedded git metadata before pruning it", () => {
  const root = repo();
  git(root, "init", "-q", "src/sub");
  expect(scanWorkingTree(root, loadConfig(root)).findings.map((f) => f.rule)).toContain(
    "no-embedded-git-repo",
  );
});

it("does not let ignored symlinks hide changes to protected ancestors", () => {
  const root = repo({ ".gitignore": "scripts\n", "other/check.sh": "exit 0" });
  fs.symlinkSync("other", path.join(root, "scripts"));
  const result = evaluateCheck(root, undefined, { baseRef: "HEAD", protectConfigs: true });
  expect(result.violations).toContainEqual(
    expect.objectContaining({ path: "scripts", rule: "protected-config-modified" }),
  );
});

it("uses base manifests for grants and still denies head routes to tests", () => {
  const root = repo({
    "slop-guard.toml": '[ts]\ndomain_paths=["src"]',
    "src/clean.ts": "export {};",
    "src/local.ts": "export {};",
    "src/b.test.ts": "export {};",
    "package.json": "{}",
    "tsconfig.json": "{}",
  });
  put(root, {
    "src/a.ts": 'import "#local";import "@app/clean";import "#bad";',
    "package.json": '{"imports":{"#local":"./src/clean.ts","#bad":"./src/b.test.ts"}}',
    "tsconfig.json": '{"compilerOptions":{"paths":{"@app/*":["./src/*.ts"]}}}',
  });
  const hits = evaluateCheck(root, undefined, { baseRef: "HEAD" }).violations;
  expect(hits.filter((f) => f.rule === "domain-purity").map((f) => f.symbol)).toEqual([
    "#local",
    "@app/clean",
    "#bad",
  ]);
  expect(hits.some((f) => f.rule === "layer-boundary-violation" && f.blocking)).toBe(true);
  recordApproval(root);
  expect(
    evaluateCheck(root, undefined, { baseRef: "HEAD", protectConfigs: true }).violations.some(
      (f) => f.symbol === "#local",
    ),
  ).toBe(false);
});

it.each([false, true])(
  "discloses head extends and ignored files with protectConfigs=%s",
  (protectConfigs) => {
    const root = repo({
      "tsconfig.json": "{}",
      "slop-guard.toml": '[ts]\nextra_protected_paths=["scripts/"]',
    });
    put(root, {
      "slop-guard.toml": '[ts]\nextra_protected_paths=["scripts/"]\n',
      ".gitignore": "scripts/secret.sh\n.github/workflows/secret.yml\nmore.json\n",
      ".github/workflows/secret.yml": "secret",
      "scripts/secret.sh": "exit 0",
      "tsconfig.json": '{"extends":["./rules"]}',
      "rules.json": '{"extends":"./more.json"}',
      "more.json": "{}",
    });
    const files = [
      ".github/workflows/secret.yml",
      ".gitignore",
      "more.json",
      "rules.json",
      "scripts/secret.sh",
      "slop-guard.toml",
      "tsconfig.json",
    ];
    recordApproval(root);
    const result = evaluateCheck(root, undefined, {
      baseRef: "HEAD",
      protectConfigs,
    });
    expect(result.configChangesAllowed).toEqual(files);
    expect(result.ok).toBe(true);
    fs.unlinkSync(path.join(root, "slop-guard.approval"));
    const denied = evaluateCheck(root, undefined, { baseRef: "HEAD", protectConfigs: true });
    expect(denied.violations.map((f) => f.path)).toEqual(
      expect.arrayContaining([".github/workflows/secret.yml", ".gitignore", "scripts/secret.sh"]),
    );
  },
);

it("protects newly discovered workspace configs even without a change to a base manifest", () => {
  const root = repo({ "package.json": '{"workspaces":["packages/*"]}' });
  put(root, { "packages/new/package.json": "{}", "packages/new/src/b.ts": "export {};" });
  recordApproval(root);
  const paths = ["packages/new/package.json", "packages/new/src/"];
  expect(readApproval(root, "ts")?.paths).toEqual(paths);
  const options = { baseRef: "HEAD", protectConfigs: true };
  expect(evaluateCheck(root, undefined, options)).toMatchObject({
    ok: true,
    policySource: "head",
    configChangesAllowed: paths,
  });
  put(root, { "packages/new/package.json": "{ }" });
  const stale = evaluateCheck(root, undefined, options);
  expect(stale.policySource).toBe("base");
  expect(stale.violations.map((finding) => finding.path)).toEqual([
    "packages/new/src/b.ts",
    "packages/new/package.json",
  ]);
  put(root, { "slop-guard.toml": "[ts]" });
  recordApproval(root);
  const result = evaluateCheck(root, undefined, options);
  expect(result.configChangesAllowed).toEqual([
    "packages/new/package.json",
    "packages/new/src/",
    "slop-guard.toml",
    "src/",
  ]);
  expect(result.ok).toBe(true);
});

it.each(["tracked", "untracked", "ignored", "outside git"])(
  "honors explicit excludes on disk and in snapshots for %s files",
  (kind) => {
    const file = "src/vendor/a.ts";
    const root = repo({
      "slop-guard.toml": '[ts]\nexclude_paths=["src/vendor"]',
      ".gitignore": kind === "ignored" ? "src/vendor/" : "",
    });
    put(root, { [file]: "export const x:any=1;" });
    if (kind === "tracked") {
      git(root, "add", ".");
      git(root, "commit", "-qm", "vendor");
    }
    if (kind === "outside git") {
      fs.rmSync(path.join(root, ".git"), { recursive: true });
      put(root, {
        "node_modules/pkg/package.json": "{}",
        "src/dist/ignored.ts": "export const x:any=1;",
      });
    }
    const options = kind === "outside git" ? {} : { baseRef: "HEAD" };
    expect(evaluateCheck(root, undefined, options)).toMatchObject({
      violations: [],
      grandfatheredCount: 0,
      resolvedCount: 0,
    });
    expect(evaluateCheck(root).violations).toEqual([]);
  },
);

it("finds embedded git metadata in an ignored build tree", () => {
  const root = repo({ ".gitignore": "dist/" });
  git(root, "init", "-q", "dist/sub");
  expect(evaluateCheck(root).violations.map((f) => f.rule)).toContain("no-embedded-git-repo");
});

it("rejects unsupported negated pnpm workspace patterns on both trees", () => {
  const root = repo({ "pnpm-workspace.yaml": "packages: ['packages/*','!packages/excluded']" });
  for (const ref of [undefined, "HEAD"])
    expect(() => loadConfig(root, ref)).toThrow("!packages/excluded");
});

it("exempts only allowed tool configs from unscanned code in check and doctor", () => {
  const root = repo();
  const nested = "tools/vitest.config.ts";
  const files = [
    "stryker.config.mjs",
    "vitest.config.ts",
    "vite.config.ts",
    "playwright.config.ts",
    ".dependency-cruiser.cjs",
    nested,
  ];
  for (const file of files) put(root, { [file]: "export default {};" });
  put(root, {
    "slop-guard.toml": '[ts]\nextra_allowed_tool_configs=["tools/vitest.config.ts"]',
    "tools/other.ts": "export {};",
  });
  const options = { baseRef: "HEAD", protectConfigs: true };
  expect(
    evaluateCheck(root, undefined, options)
      .violations.filter((f) => f.rule === "missing-src-tree")
      .map((f) => f.path),
  ).toEqual([nested, "tools/other.ts"].toSorted());
  recordApproval(root);
  const result = evaluateCheck(root, undefined, options);
  expect(result.configChangesAllowed).toEqual([...files, "slop-guard.toml", "src/"].toSorted());
  expect(result.violations.map((f) => f.path)).toEqual(["tools/other.ts"]);
  expect(runDoctor(root).unscannedCodeFiles).toEqual(["tools/other.ts"]);
});

it("blocks symlinked allowed configs even on a full scan", () => {
  const root = repo({ "real.json": "{}" });
  fs.symlinkSync("real.json", path.join(root, "tsconfig.json"));
  expect(evaluateCheck(root).violations).toContainEqual(
    expect.objectContaining({ rule: "escaping-symlink", path: "tsconfig.json", blocking: true }),
  );
});

it("discloses a head extends target with no filename extension", () => {
  const root = repo({ "tsconfig.json": "{}" });
  put(root, {
    "tsconfig.json": '{"extends":"./rules"}',
    rules: '{"compilerOptions":{"strict":true}}',
  });
  recordApproval(root);
  expect(
    evaluateCheck(root, undefined, { baseRef: "HEAD", protectConfigs: true }).configChangesAllowed,
  ).toEqual(["rules", "tsconfig.json"]);
});

it("refuses production re-exports reaching sibling test modules from a member", () => {
  const root = repo({
    "packages/a/src/a.ts": "export {};",
    "packages/b/test/evil.ts": "export const b:any=1;",
  });
  put(root, { "packages/a/src/a.ts": 'export { b } from "../../b/test/evil.ts";' });
  expect(
    evaluateCheck(path.join(root, "packages/a"), undefined, {
      baseRef: "HEAD",
      protectConfigs: true,
    }).violations,
  ).toContainEqual(expect.objectContaining({ rule: "layer-boundary-violation", blocking: true }));
});

it("omits symbolic links from batched and on-demand commit reads", () => {
  const root = repo();
  fs.symlinkSync("a.ts", path.join(root, "src/link.ts"));
  git(root, "add", ".");
  git(root, "commit", "-qm", "link");
  for (const source of [false, true])
    expect(commitReader(root, "HEAD", loadConfig(root), source)("src/link.ts")).toBeNull();
});
it("allows only the root editorconfig by default", () => {
  const root = repo({ ".editorconfig": "root = true", "src/.editorconfig": "" });
  expect(scanWorkingTree(root, loadConfig(root)).findings.map((f) => f.path)).toEqual([
    "src/.editorconfig",
  ]);
});
it("protects extensionless extends candidates without sweeping directory contents", () => {
  const root = repo({
    "tsconfig.json": '{"extends":"./cfgdir"}',
    "cfgdir/tsconfig.json": "{}",
    "cfgdir/readme.txt": "old",
    "slop-guard.toml": '[ts]\nextra_allowed_tool_configs=["cfgdir/tsconfig.json"]',
  });
  put(root, { "cfgdir/readme.txt": "new" });
  const options = { baseRef: "HEAD", protectConfigs: true };
  recordApproval(root);
  expect(evaluateCheck(root, undefined, options).configChangesAllowed).toEqual([]);
  put(root, { "cfgdir.json": "{}" });
  recordApproval(root);
  expect(evaluateCheck(root, undefined, options).configChangesAllowed).toEqual(["cfgdir.json"]);
});

it.each(["", "tool-cache/\n"])(
  "keeps protected tool caches out of policy selection with ignore %s",
  (rules) => {
    const root = repo({
      "slop-guard.toml": '[ts]\nextra_protected_paths=["scripts/"]',
      ".gitignore": rules,
      "scripts/check.sh": "exit 0",
    });
    put(root, {
      "scripts/tool-cache/.gitignore": "*\n",
      "scripts/tool-cache/README.md": "cache",
      "scripts/node_modules/.cache/.gitignore": "*",
      "scripts/node_modules/package.json": "{}",
    });
    for (const attemptApproval of [false, true]) {
      if (attemptApproval) recordApproval(root);
      const result = evaluateCheck(root, undefined, {
        baseRef: "HEAD",
        protectConfigs: true,
      });
      expect(result.violations).toEqual([]);
      expect(result.configChangesAllowed).toEqual([]);
      expect(result.policySource).toBe("base");
    }
  },
);
it("protects ignore files in tracked directories and refuses untrusted shadow exclusions", () => {
  const root = repo();
  put(root, {
    "src/.gitignore": "dist/\n",
    "src/dist/tsconfig.json": "{}",
    "src/dist/evil.ts": "export const x:any=1;",
  });
  const options = { baseRef: "HEAD", protectConfigs: true };
  expect(
    evaluateCheck(root, undefined, options)
      .violations.map((f) => f.rule)
      .toSorted(),
  ).toEqual(["no-any-outside-shims", "no-shadow-tool-config", "protected-config-modified"]);
  recordApproval(root);
  expect(evaluateCheck(root, undefined, options).configChangesAllowed).toEqual(["src/.gitignore"]);
});
it("does not let an edited trusted ignore file hide new code", () => {
  const root = repo({ ".gitignore": "old/\n" });
  put(root, { ".gitignore": "dist/\n", "dist/evil.ts": "export const x:any=1;" });
  expect(
    evaluateCheck(root, undefined, { baseRef: "HEAD" }).violations.map((f) => f.rule),
  ).toContain("missing-src-tree");
});
it.each(["info", "global"])(
  "isolates %s exclusions for tracked files, shadows, new code and protected paths",
  (kind) => {
    const root = repo({
      "slop-guard.toml": '[ts]\nextra_protected_paths=["scripts/"]',
      "scripts/ok.sh": "",
    });
    const rules = "dist/\nsrc/a.ts\nscripts/evil.sh\n";
    if (kind === "info") put(root, { ".git/info/exclude": rules });
    else {
      put(root, {
        personal: rules,
        "global-config": `[core]\n excludesFile = ${path.join(root, "personal")}\n`,
      });
      vi.stubEnv("GIT_CONFIG_GLOBAL", path.join(root, "global-config"));
    }
    try {
      const options = { baseRef: "HEAD", protectConfigs: true };
      expect(evaluateCheck(root, undefined, options).violations).toEqual([]);
      put(root, {
        "dist/tsconfig.json": "{}",
        "dist/evil.ts": "export const x:any=1;",
        "scripts/evil.sh": "",
      });
      expect(
        evaluateCheck(root, undefined, options)
          .violations.map((f) => f.rule)
          .toSorted(),
      ).toEqual(["missing-src-tree", "no-shadow-tool-config", "protected-config-modified"]);
    } finally {
      vi.unstubAllEnvs();
    }
  },
);
it("finds bare repositories under ignored output without descending into node_modules", () => {
  const root = repo({ ".gitignore": "dist/\nnode_modules/\n" });
  git(root, "init", "--bare", "-q", "dist/bare");
  git(root, "init", "-q", "node_modules/example");
  expect(scanWorkingTree(root, loadConfig(root)).findings.map((f) => f.path)).toEqual([
    "dist/bare",
  ]);
});

it("uses one NUL-delimited ignore query even when checking a JUnit report", () => {
  const root = repo({
    ".gitignore": "output/\n",
    "junit.xml": '<testsuites><testcase name="ok"/></testsuites>',
  });
  put(root, { "output/unused.txt": "ignored" });
  const trace = path.join(root, "trace");
  execFileSync(
    process.execPath,
    [path.resolve("dist/cli.js"), "check", ".", "--base", "HEAD", "--junit", "junit.xml"],
    { cwd: root, env: { ...process.env, GIT_TRACE: trace } },
  );
  expect(
    fs
      .readFileSync(trace, "utf8")
      .split("\n")
      .filter((line) => line.includes("git check-ignore")),
  ).toHaveLength(1);
});

it.each([false, true])("keeps undisclosed ignore rules untrusted with base policy %s", (policy) => {
  const root = repo(policy ? { "slop-guard.toml": "[ts]" } : {});
  put(root, { "work/.gitignore": "hidden/\n", "work/hidden/tsconfig.json": "{}" });
  for (const attemptApproval of [false, true]) {
    if (attemptApproval) recordApproval(root);
    const result = evaluateCheck(root, undefined, {
      baseRef: "HEAD",
      protectConfigs: true,
    });
    expect(result.policySource).toBe("base");
    expect(result.configChangesAllowed).toEqual([]);
    expect(result.violations.map((f) => f.path)).toEqual(["work/hidden/tsconfig.json"]);
  }
  put(root, { ".editorconfig": "root = true" });
  recordApproval(root);
  const approved = evaluateCheck(root, undefined, { baseRef: "HEAD", protectConfigs: true });
  expect(approved.policySource).toBe("head");
  expect(approved.configChangesAllowed).toEqual([".editorconfig"]);
  expect(approved.violations.map((f) => f.path)).toEqual(["work/hidden/tsconfig.json"]);
});
