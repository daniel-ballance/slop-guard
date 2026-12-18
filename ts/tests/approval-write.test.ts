import * as records from "../src/approval-record.ts";
import fs from "node:fs";
import path from "node:path";
import { expect, it, vi } from "vitest";
import { approve } from "../src/approve.ts";
import { evaluateCheck } from "../src/index.ts";
import { capture, recordApproval, repo } from "./policy-repo.ts";

const { APPROVAL_FILE, readApproval } = records;
const options = { baseRef: "HEAD", protectConfigs: true };

it("refuses a directory at the record path and leaves its contents alone", () => {
  const root = repo("[ts]");
  const file = path.join(root, APPROVAL_FILE);
  fs.mkdirSync(file);
  fs.writeFileSync(path.join(file, "existing"), "intact");
  fs.writeFileSync(path.join(root, "package.json"), "{}");
  capture();
  expect(approve(root, "HEAD", true, () => "approve")).toBe(2);
  expect(console.error).toHaveBeenCalledWith(expect.stringContaining("regular file"));
  expect(fs.readFileSync(path.join(file, "existing"), "utf8")).toBe("intact");
  expect(evaluateCheck(root, undefined, options).violations.map((f) => f.path)).toEqual([
    "package.json",
    APPROVAL_FILE,
  ]);
});

it.each([true, false])("cleans up a failed flush with prior approval %s", (existing) => {
  const root = repo("[ts]");
  const file = path.join(root, APPROVAL_FILE);
  fs.writeFileSync(path.join(root, "package.json"), "{}");
  if (existing) recordApproval(root);
  const before = existing ? fs.readFileSync(file) : null;
  fs.writeFileSync(path.join(root, "package.json"), "{ }");
  const files = fs.readdirSync(root);
  capture();
  const flush = vi.spyOn(fs, "fsyncSync").mockImplementationOnce(() => {
    throw new Error("flush failed");
  });
  expect(approve(root, "HEAD", true, () => "approve")).toBe(2);
  expect(flush).toHaveBeenCalledOnce();
  expect(console.error).toHaveBeenCalledWith(expect.stringContaining("flush failed"));
  expect(fs.readdirSync(root)).toEqual(files);
  expect(fs.existsSync(file) ? fs.readFileSync(file) : null).toEqual(before);
});

it("renames a flushed record in the checked root and preserves the previous one on failure", () => {
  const root = repo("[ts]");
  const file = path.join(root, APPROVAL_FILE);
  fs.writeFileSync(path.join(root, "package.json"), "{}");
  recordApproval(root);
  const before = fs.readFileSync(file, "utf8");
  fs.writeFileSync(path.join(root, "package.json"), "{ }");
  const files = fs.readdirSync(root);
  const flush = vi.spyOn(fs, "fsyncSync");
  const rename = vi.spyOn(fs, "renameSync").mockImplementationOnce(() => {
    throw new Error("rename failed");
  });
  capture();
  expect(approve(root, "HEAD", true, () => "approve")).toBe(2);
  expect(flush).toHaveBeenCalledBefore(rename);
  expect(rename).toHaveBeenCalledWith(expect.any(String), file);
  expect(path.dirname(String(rename.mock.calls[0]?.[0]))).toBe(root);
  expect(fs.readdirSync(root)).toEqual(files);
  expect(fs.readFileSync(file, "utf8")).toBe(before);
});

it("reads UTF-8 bytes without newline translation and rejects unknown top-level keys", () => {
  const root = repo("[ts]");
  const file = path.join(root, APPROVAL_FILE);
  fs.writeFileSync(path.join(root, "package.json"), "{}");
  recordApproval(root);
  const record = readApproval(root, "ts");
  const text = fs.readFileSync(file, "utf8");
  fs.writeFileSync(file, text.replaceAll("\n", "\r\n"));
  expect(readApproval(root, "ts")).toEqual(record);
  for (const input of [
    "\ufeff" + text,
    text.replaceAll("\n", "\r"),
    Buffer.concat([Buffer.from([35, 255, 10]), Buffer.from(text)]),
    "extra=true\n" + text,
    text + "[other]\n",
  ]) {
    fs.writeFileSync(file, input);
    const result = evaluateCheck(root, undefined, options);
    expect(result.policySource).toBe("base");
    expect(result.violations).toContainEqual(
      expect.objectContaining({
        path: APPROVAL_FILE,
        message: expect.stringContaining("cannot be read"),
      }),
    );
  }
});

it("ignores a failed full diff but rejects a control character for explicit approval", () => {
  const root = repo('[ts]\nextra_protected_paths=["gates/"]');
  fs.mkdirSync(path.join(root, "gates"));
  fs.writeFileSync(path.join(root, "gates/ok"), "ok");
  recordApproval(root);
  fs.writeFileSync(path.join(root, "gates/bad\x7f"), "bad");
  const run = capture();
  const args = ["check", root, "--base", "HEAD", "--json"];
  const result = run(args);
  expect(result).toMatchObject({ code: 0, json: { policy_source: "base" } });
  fs.unlinkSync(path.join(root, APPROVAL_FILE));
  expect(run(args)).toEqual(result);
  expect(run(["approve", root, "--base", "HEAD"])).toMatchObject({
    code: 2,
    stderr: expect.stringContaining("ASCII control"),
  });
});

it.each([0o077, 0o000])("sets record permissions independently of umask %i", (mask) => {
  const root = repo("[ts]");
  const file = path.join(root, APPROVAL_FILE);
  fs.writeFileSync(path.join(root, "package.json"), "{}");
  const previous = process.umask(mask);
  try {
    recordApproval(root);
    expect(fs.statSync(file).mode & 0o777).toBe(0o644);
    for (const mode of [0o664, 0o444, 0o755]) {
      fs.chmodSync(file, mode);
      recordApproval(root);
      expect(fs.statSync(file).mode & 0o777).toBe(mode);
    }
  } finally {
    process.umask(previous);
  }
});

it("rejects a matching full diff that lost a protected change after the first scan", () => {
  const root = repo("[ts]");
  fs.writeFileSync(path.join(root, ".editorconfig"), "root = true");
  recordApproval(root);
  const policy = path.join(root, "slop-guard.toml");
  fs.writeFileSync(policy, "[ts]\nmax_file_loc=500");
  vi.spyOn(records, "readApproval").mockImplementationOnce((dir, engine) => {
    fs.writeFileSync(policy, "[ts]");
    return readApproval(dir, engine);
  });
  expect(evaluateCheck(root, undefined, options)).toMatchObject({
    ok: false,
    policySource: "base",
    configChangesAllowed: [],
    violations: [
      { path: ".editorconfig" },
      { path: "slop-guard.toml" },
      { path: APPROVAL_FILE, message: expect.stringContaining("covers different changes") },
    ],
  });
  expect(evaluateCheck(root, undefined, options)).toMatchObject({
    ok: true,
    policySource: "head",
    configChangesAllowed: [".editorconfig"],
  });
});
