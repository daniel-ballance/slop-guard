import fs from "node:fs";
import path from "node:path";
import { expect, it, vi } from "vitest";
import { approve } from "../src/approve.ts";
import { APPROVAL_FILE, readApproval } from "../src/approval-record.ts";
import { evaluateCheck, loadConfig, runDoctor } from "../src/index.ts";
import { capture, commit, mismatchMessage, recordApproval, repo } from "./policy-repo.ts";

const options = { baseRef: "HEAD", protectConfigs: true };
const policy = "slop-guard.toml";
const digest = "sha256:f7caa699a16ea44ea34bb7006c89248db3e0ac266a06c495b1bcd1a17cbe43b7";
const header =
  "# Written by `slop-guard approve`. An owner records approval here; do not edit by hand.";
const python = `[python]
digest = "${digest}"
paths = [
    "a.toml",
    "dir/b.json",
    "z.lock",
]
`;

function write(root: string, file: string, contents: string) {
  fs.writeFileSync(path.join(root, file), contents);
}

it("requires one base and rejects the removed flag and unattended options", () => {
  const run = capture();
  for (const flag of ["--allow-config-changes", "--allow-config-changes=true"]) {
    const result = run(["check", "--base", "HEAD", flag]);
    expect(result.code).toBe(2);
    expect(result.stderr).toContain("removed in 0.3.0");
    expect(result.stderr).toContain("slop-guard-ts approve --base <ref>");
  }
  for (const args of [[], ["--base="], ["--base=HEAD", "--base=HEAD"], ["--yes"], ["--json"]])
    expect(run(["approve", ...args]).code).toBe(2);
  for (const command of [[], ["check"], ["approve"]]) {
    const { stdout } = run([...command, "--help"]);
    expect(stdout).toContain(APPROVAL_FILE);
    expect(stdout).not.toContain("allow-config-changes");
  }
  expect(run(["approve", "-h"]).stdout).not.toContain("--json");
  expect(run(["--version"]).stdout).toBe("slop-guard-ts 0.3.0");
});

it("leaves an unused record untouched even without a terminal", () => {
  const root = repo("[ts]");
  write(root, APPROVAL_FILE, "broken");
  const run = capture();
  expect(run(["approve", root, "--base", "HEAD"])).toMatchObject({
    code: 0,
    stdout: "No protected changes to approve.",
  });
  expect(fs.readFileSync(path.join(root, APPROVAL_FILE), "utf8")).toBe("broken");
  expect(evaluateCheck(root, undefined, options)).toMatchObject({ ok: true, policySource: "base" });
  write(root, "package.json", "{}");
  expect(evaluateCheck(root, undefined, { baseRef: "HEAD" })).toMatchObject({
    ok: true,
    policySource: "base",
  });
  expect(evaluateCheck(root).policySource).toBe("worktree");
});

it("lists each change and requires an exact confirmed reply at a terminal", () => {
  const root = repo("[ts]");
  write(root, "package.json", "{}");
  commit(root);
  fs.unlinkSync(path.join(root, policy));
  write(root, "package.json", '{"name":"test"}');
  write(root, "waivers.toml", "");
  const out = vi.spyOn(console, "log").mockImplementation(() => {});
  const err = vi.spyOn(console, "error").mockImplementation(() => {});
  const prompt = vi.fn<(prompt: string) => string>(() => "Approve");
  expect(approve(root, "HEAD", false, prompt)).toBe(2);
  expect(prompt).not.toHaveBeenCalled();
  expect(err).toHaveBeenCalledWith(expect.stringContaining("a person at a terminal"));
  expect(out.mock.calls.flat()).toEqual([
    "modified  package.json",
    "deleted  slop-guard.toml",
    "added  waivers.toml",
    expect.stringMatching(
      /Review with: git --literal-pathspecs -C .* diff --no-relative --ignore-submodules=none HEAD -- package.json slop-guard.toml waivers.toml$/,
    ),
    "Read any untracked files directly. Git diff omits them.",
  ]);
  expect(fs.existsSync(path.join(root, APPROVAL_FILE))).toBe(false);
  expect(approve(root, "HEAD", true, prompt)).toBe(1);
  expect(prompt).toHaveBeenCalledWith('Type "approve" to record approval of these 3 path(s): ');
  expect(out).toHaveBeenCalledWith("Not approved.");
  expect(fs.existsSync(path.join(root, APPROVAL_FILE))).toBe(false);
  expect(approve(root, "HEAD", true, () => "  approve \n")).toBe(0);
  expect(out).toHaveBeenCalledWith(expect.stringContaining("Commit slop-guard.approval"));
  expect(readApproval(root, "ts")?.paths).toEqual(["package.json", policy, "waivers.toml"]);
});

it("canonicalizes the Python table and replaces only the TypeScript approval", () => {
  const root = repo();
  write(root, policy, '[ts]\nextra_protected_paths=["gates/"]');
  fs.mkdirSync(path.join(root, "gates"));
  write(root, 'gates/é"check', "test");
  write(
    root,
    APPROVAL_FILE,
    `[ts]\nbad=1\n[python]\npaths=['a.toml', 'dir/b.json', 'z.lock']\ndigest='${digest}'`,
  );
  recordApproval(root);
  const file = path.join(root, APPROVAL_FILE);
  const first = fs.readFileSync(file, "utf8");
  const table = readApproval(root, "ts");
  expect(first).toBe(`${header}

${python}
[ts]
digest = "${table?.digest}"
paths = [
    "gates/é\\"check",
    "slop-guard.toml",
    "src/",
]
`);
  recordApproval(root);
  expect(fs.readFileSync(file, "utf8")).toBe(first);
  write(root, policy, "[ts]");
  recordApproval(root);
  expect(fs.readFileSync(file, "utf8")).toContain(header + "\n\n" + python + "\n[ts]\n");
  expect(readApproval(root, "ts")?.paths).toEqual([policy, "src/"]);
});

it.each([
  "[python]\npaths=[]",
  "\ufeff" + python,
  python.replace("dir/b.json", "a.toml"),
  python.replace("z.lock", "z\\u007f"),
  python.replace("z.lock", "z\\t"),
  python.replaceAll("\n", "\r"),
  "other=true\n" + python,
  python + "[other]\n",
  "[python]\ndigest=123",
  "[python",
  `[python]\ndigest="${digest}"\npaths=["z","a"]`,
])("refuses to overwrite a malformed Python table %s", (original) => {
  const root = repo();
  write(root, policy, "[ts]");
  write(root, APPROVAL_FILE, original);
  vi.spyOn(console, "log").mockImplementation(() => {});
  const err = vi.spyOn(console, "error").mockImplementation(() => {});
  expect(approve(root, "HEAD", true, () => "approve")).toBe(2);
  expect(err).toHaveBeenCalledWith(expect.stringContaining("Cannot write slop-guard.approval"));
  expect(fs.readFileSync(path.join(root, APPROVAL_FILE), "utf8")).toBe(original);
});

it("only reads the root TypeScript table and keeps first adoption guidance until approval", () => {
  const root = repo();
  write(root, policy, "[ts]");
  recordApproval(root);
  fs.renameSync(path.join(root, APPROVAL_FILE), path.join(root, "src", APPROVAL_FILE));
  const run = capture();
  const args = ["check", root, "--base", "HEAD", "--protect-configs", "--json"];
  for (const content of [null, python]) {
    if (content) write(root, APPROVAL_FILE, content);
    const result = run(args);
    expect(result.code).toBe(1);
    expect(result.json).toMatchObject({
      policy_source: "base",
      violations: [
        {
          path: policy,
          blocking: true,
          message: expect.stringMatching(
            /first adoption.*slop-guard-ts approve --base <ref> at a terminal and commit slop-guard.approval/,
          ),
        },
      ],
    });
  }
  recordApproval(root);
  expect(run(args)).toMatchObject({
    code: 0,
    stderr: expect.stringContaining(
      "Approved by slop-guard.approval: slop-guard.toml, src/. The head policy is in effect for both scans.",
    ),
    json: { policy_source: "head", policy_sha: null, config_changes_allowed: [policy, "src/"] },
  });
  write(
    root,
    APPROVAL_FILE,
    fs
      .readFileSync(path.join(root, APPROVAL_FILE), "utf8")
      .replace("[python]", "[python]\nextra=true"),
  );
  expect(run(args).code).toBe(0);
});

it.each([
  "invalid TOML",
  "ts = false",
  "[ts]\npaths=[]",
  python.replace("[python]", "[ts]").replace("dir/b.json", "a.toml"),
  python.replace("[python]", "[ts]").replace("a.toml", "z.toml"),
  python.replace("[python]", "[ts]").replace("z.lock", "z\\u0000"),
  python.replace("[python]", "[ts]").replace("z.lock", "z\\u007f"),
  python.replace("[python]", "[ts]").replaceAll("\n", "\r"),
  "[unknown]\n",
  "unexpected=1\n" + python.replace("[python]", "[ts]"),
  `[ts]\ndigest="${digest}"\npaths=[1]`,
  `[ts]\ndigest="${digest}"\npaths="a"`,
  `[ts]\ndigest="${digest}"\npaths=["a"]\nextra=true`,
  `[ts]\ndigest="${digest.toUpperCase()}"\npaths=[]`,
  '[ts]\ndigest="sha256:abc"\npaths=[]',
  "[ts]\ndigest=1\npaths=[]",
])("blocks unreadable records alongside the normal findings for %s", (text) => {
  const root = repo();
  write(root, policy, "invalid head policy");
  write(root, APPROVAL_FILE, text);
  expect(evaluateCheck(root, undefined, options)).toMatchObject({
    policySource: "base",
    configChangesAllowed: [],
    ok: false,
    violations: [
      { path: policy, blocking: true },
      {
        path: APPROVAL_FILE,
        rule: "protected-config-modified",
        blocking: true,
        message: expect.stringContaining("cannot be read"),
      },
    ],
  });
});

it("binds the full protected diff, including changes beyond the ordinary check", () => {
  const root = repo("[ts]");
  write(root, policy, "[ts]\nmax_file_loc=500");
  write(root, "package.json", "{}");
  recordApproval(root);
  const run = capture();
  const args = ["check", root, "--base", "HEAD", "--json"];
  write(root, "src/a.ts", "export const b=2;");
  expect(run(args)).toMatchObject({
    code: 0,
    json: { policy_source: "head", config_changes_allowed: ["package.json", policy] },
  });
  commit(root);
  expect(run(["check", root, "--base", "HEAD^"]).code).toBe(0);
  args[3] = "HEAD^";
  for (const content of ["{ }", null]) {
    if (content) write(root, "package.json", content);
    else fs.unlinkSync(path.join(root, "package.json"));
    const result = run(args);
    expect(result.code).toBe(1);
    expect(result.stdout).not.toContain("sha256:");
    expect(result.json).toMatchObject({
      policy_source: "base",
      config_changes_allowed: [],
      violations: [
        { path: policy },
        {
          path: APPROVAL_FILE,
          rule: "protected-config-modified",
          blocking: true,
          message: mismatchMessage,
        },
      ],
    });
  }
});

it("requires the paths to match even when the digest matches", () => {
  const root = repo();
  write(root, policy, "[ts]");
  recordApproval(root);
  const file = path.join(root, APPROVAL_FILE);
  write(root, APPROVAL_FILE, fs.readFileSync(file, "utf8").replace('"slop-guard.toml"', '"other"'));
  expect(evaluateCheck(root, undefined, options).violations.map((v) => v.path)).toEqual([
    policy,
    APPROVAL_FILE,
  ]);
});

it("excludes the record from protection, shadow checks and unscanned code even if listed", () => {
  const root = repo('[ts]\nextra_protected_paths=["slop-guard.approval"]');
  write(root, APPROVAL_FILE, "broken");
  write(root, "tsconfig.json", '{"extends":"./slop-guard.approval"}');
  commit(root);
  expect(loadConfig(root).protectedPaths).not.toContain(APPROVAL_FILE);
  for (const content of ["changed", null]) {
    if (content) write(root, APPROVAL_FILE, content);
    else fs.unlinkSync(path.join(root, APPROVAL_FILE));
    expect(evaluateCheck(root, undefined, options)).toMatchObject({
      ok: true,
      policySource: "base",
      configChangesAllowed: [],
    });
    expect(runDoctor(root).unscannedCodeFiles).toEqual([]);
  }
  write(root, "package.json", "{}");
  recordApproval(root);
  expect(evaluateCheck(root, undefined, options)).toMatchObject({
    ok: true,
    configChangesAllowed: ["package.json"],
  });
});

it("keeps inferred base roots under approval even after workspace removal", () => {
  const root = repo("[ts]");
  write(root, "package.json", '{"workspaces":["lib"]}');
  fs.mkdirSync(path.join(root, "lib"));
  write(root, "lib/package.json", "{}");
  write(root, "lib/a.ts", "export const a=1;");
  commit(root);
  write(root, "package.json", "{}");
  recordApproval(root);
  const result = evaluateCheck(root, undefined, options);
  expect(result.config.sourceRoots).toContain("lib");
  expect(result.policySource).toBe("head");
});

it("distinguishes root and member paths with the same file name", () => {
  const root = repo();
  const member = path.join(root, "lib");
  fs.mkdirSync(path.join(member, "src"), { recursive: true });
  write(member, policy, "[ts]");
  write(member, "src/a.ts", "export {};");
  write(member, "package.json", "{}");
  write(root, "package.json", "{}");
  recordApproval(member);
  expect(evaluateCheck(member, undefined, options).configChangesAllowed).toEqual([
    "../package.json",
    "package.json",
    policy,
    "src/",
  ]);
  write(root, "package.json", "{ }");
  expect(evaluateCheck(member, undefined, options).policySource).toBe("base");
});

it("refuses to read or overwrite a symlinked approval", () => {
  const root = repo();
  write(root, policy, "[ts]");
  const target = path.join(root, "other");
  fs.writeFileSync(target, python);
  fs.symlinkSync(target, path.join(root, APPROVAL_FILE));
  capture();
  expect(approve(root, "HEAD", true, () => "approve")).toBe(2);
  expect(fs.readFileSync(target, "utf8")).toBe(python);
  expect(evaluateCheck(root, undefined, options).violations.map((v) => v.path)).toEqual([
    policy,
    APPROVAL_FILE,
  ]);
});

it.each(["a\tb", "a\nb", "a\rb", "a\x01b", "a\x1fb", "a\x7fb"])(
  "reports ambiguous protected path %j as an operational error",
  (file) => {
    const root = repo('[ts]\nextra_protected_paths=["gates/"]');
    fs.mkdirSync(path.join(root, "gates"));
    write(root, "gates/" + file, "check");
    const run = capture();
    for (const args of [["approve"], ["check", "--protect-configs"]]) {
      const result = run([...args, root, "--base", "HEAD"]);
      expect(result.code).toBe(2);
      expect(result.stderr).toContain("ASCII control");
      expect(result.stderr).toContain(
        JSON.stringify("gates/" + file).replaceAll("\x7f", "\\u007f"),
      );
    }
    expect(fs.existsSync(path.join(root, APPROVAL_FILE))).toBe(false);
  },
);

it("matches a different base commit with the same blobs and rejects changed base content", () => {
  const root = repo("[ts]");
  write(root, "src/a.ts", "export const a = 2;");
  commit(root);
  write(root, policy, "[ts]\nmax_file_loc=500");
  commit(root);
  write(root, policy, "[ts]\nmax_file_loc=400");
  recordApproval(root, "HEAD^^");
  expect(evaluateCheck(root, undefined, { baseRef: "HEAD^" })).toMatchObject({
    policySource: "head",
    configChangesAllowed: [policy],
  });
  expect(evaluateCheck(root, undefined, options).violations.map((v) => v.path)).toEqual([
    policy,
    APPROVAL_FILE,
  ]);
});

it("binds approval to what was displayed before prompting", () => {
  const root = repo();
  write(root, policy, "[ts]");
  capture();
  expect(
    approve(root, "HEAD", true, () => {
      write(root, policy, "[ts]\nmax_file_loc=900");
      return "approve";
    }),
  ).toBe(0);
  expect(evaluateCheck(root, undefined, options).policySource).toBe("base");
  write(root, policy, "[ts]");
  expect(evaluateCheck(root, undefined, options).policySource).toBe("head");
});

it("binds untracked protected directories hidden by a changed ignore rule", () => {
  const root = repo("[ts]");
  const workflow = ".github/workflows/x.yml";
  fs.mkdirSync(path.join(root, ".github/workflows"), { recursive: true });
  write(root, ".gitignore", ".github/\n");
  write(root, workflow, "name: v1\n");
  const paths = [workflow, ".gitignore"];
  expect(evaluateCheck(root, undefined, options).violations.map((v) => v.path)).toEqual(paths);
  recordApproval(root);
  expect(readApproval(root, "ts")?.paths).toEqual(paths);
  expect(evaluateCheck(root, undefined, options)).toMatchObject({
    ok: true,
    configChangesAllowed: paths,
  });
  write(root, workflow, "name: v2\n");
  expect(evaluateCheck(root, undefined, options).violations.map((v) => v.path)).toEqual([
    ...paths,
    APPROVAL_FILE,
  ]);
});

it("drops deleted inferred source roots after approved workspace removal", () => {
  const root = repo("[ts]");
  fs.rmSync(path.join(root, "src"), { recursive: true });
  write(root, "package.json", '{"workspaces":["packages/*"]}');
  for (const member of ["packages/a", "packages/b"]) {
    fs.mkdirSync(path.join(root, member, "src"), { recursive: true });
    write(root, member + "/package.json", "{}");
    write(root, member + "/src/x.ts", "export {};");
  }
  commit(root);
  fs.rmSync(path.join(root, "packages/b"), { recursive: true });
  const paths = ["packages/b/package.json", "packages/b/src/"];
  const log = vi.spyOn(console, "log").mockImplementation(() => {});
  recordApproval(root);
  expect(log.mock.calls.flat().slice(0, 4)).toEqual([
    "deleted  packages/b/package.json",
    "removed root  packages/b/src/ (source)",
    expect.stringMatching(/ HEAD -- packages\/b\/package.json$/),
    "Read any untracked files directly. Git diff omits them.",
  ]);
  expect(readApproval(root, "ts")?.paths).toEqual(paths);
  expect(evaluateCheck(root, undefined, options)).toMatchObject({
    ok: true,
    policySource: "head",
    config: { sourceRoots: ["packages/a/src"] },
    configChangesAllowed: paths,
  });
});

it("keeps ordinary findings unchanged when the head policy cannot load", () => {
  const root = repo("[ts]");
  write(root, policy, "[ts]\n");
  recordApproval(root);
  write(root, policy, "[ts");
  expect(evaluateCheck(root, undefined, options)).toMatchObject({
    policySource: "base",
    violations: [{ path: policy, rule: "protected-config-modified", blocking: true }],
  });
  write(root, policy, "[ts]");
  write(root, "package.json", '{"workspaces":["!unsupported"]}');
  expect(evaluateCheck(root, undefined, { baseRef: "HEAD" })).toMatchObject({
    ok: true,
    policySource: "base",
    configChangesAllowed: [],
  });
});

it.each([
  ["tsconfig.json", "{ broken"],
  ["tsconfig.json", '{"extends":"../outside.json"}'],
  ["packages/b/tsconfig.json", "{ broken"],
])("ignores a stale record when %s contains %s", (file, content) => {
  const root = repo("[ts]");
  write(root, "package.json", '{"workspaces":["packages/*"]}');
  write(root, "tsconfig.json", "{}");
  commit(root);
  write(root, ".editorconfig", "root = true");
  recordApproval(root);
  commit(root);
  fs.mkdirSync(path.dirname(path.join(root, file)), { recursive: true });
  write(root, file, content);
  const run = capture();
  const check = () =>
    [[], ["--protect-configs"]].map((flags) =>
      run(["check", root, "--base", "HEAD", "--json", ...flags]),
    );
  const withRecord = check();
  expect(run(["approve", root, "--base", "HEAD"]).code).toBe(2);
  fs.unlinkSync(path.join(root, APPROVAL_FILE));
  expect(withRecord).toEqual(check());
  expect(withRecord.map((result) => result.code)).toEqual(
    file === "tsconfig.json" ? [0, 1] : [1, 1],
  );
});

it("exempts only the checked root record when its name is protected above and below it", () => {
  const root = repo();
  const member = path.join(root, "app");
  fs.mkdirSync(path.join(member, "src"), { recursive: true });
  write(member, "src/a.ts", "export {};");
  write(member, policy, '[ts]\nextra_protected_paths=["slop-guard.approval","gates/"]');
  commit(root);
  fs.mkdirSync(path.join(member, "gates"));
  const paths = ["../slop-guard.approval", "gates/slop-guard.approval"];
  for (const file of paths) write(member, file, "ordinary file");
  expect(evaluateCheck(member, undefined, options).violations.map((v) => v.path)).toEqual(paths);
  recordApproval(member);
  expect(readApproval(member, "ts")?.paths).toEqual(paths);
  expect(evaluateCheck(member, undefined, options)).toMatchObject({
    ok: true,
    policySource: "head",
    configChangesAllowed: paths,
  });
  for (const file of paths) {
    write(member, file, "changed");
    expect(evaluateCheck(member, undefined, options).policySource).toBe("base");
    write(member, file, "ordinary file");
  }
});

it("explains a committed record left over from an earlier change", () => {
  const root = repo("[ts]");
  write(root, "package.json", "{}");
  recordApproval(root);
  commit(root);
  write(root, ".editorconfig", "root = true");
  const result = capture()(["check", root, "--base", "HEAD", "--protect-configs"]);
  expect(result.code).toBe(1);
  expect(result.stdout).toContain(".editorconfig:1: [protected-config-modified]");
  expect(result.stdout).toContain(
    "slop-guard.approval:1: [protected-config-modified] " + mismatchMessage,
  );
});
