import { approve } from "../src/approve.ts";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, vi } from "vitest";
import { main } from "../src/index.ts";

export const mismatchMessage =
  "slop-guard.approval records approval of a different set of changes. It may be left over from an earlier change or predate a later edit. An owner must review the listed paths, run slop-guard-ts approve --base <ref> at a terminal to replace it, and commit slop-guard.approval.";

const dirs: string[] = [];
export function repo(policy?: string): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "base-policy-"));
  dirs.push(dir);
  fs.mkdirSync(path.join(dir, "src"));
  fs.writeFileSync(path.join(dir, "src/a.ts"), "export const a = 1;");
  if (policy !== undefined) fs.writeFileSync(path.join(dir, "slop-guard.toml"), policy);
  for (const args of [
    ["init", "-q"],
    ["add", "."],
    ["-c", "user.name=Test", "-c", "user.email=", "commit", "-qm", "base"],
  ])
    execFileSync("git", args, { cwd: dir });
  return dir;
}

afterEach(() => {
  for (const dir of dirs.splice(0)) fs.rmSync(dir, { force: true, recursive: true });
});

export function commit(root: string) {
  execFileSync("git", ["add", "."], { cwd: root });
  execFileSync("git", ["-c", "user.name=Test", "-c", "user.email=", "commit", "-qm", "update"], {
    cwd: root,
  });
}

export function capture() {
  const out = vi.spyOn(console, "log").mockImplementation(() => {});
  const err = vi.spyOn(console, "error").mockImplementation(() => {});
  return (args: string[]) => {
    out.mockClear();
    err.mockClear();
    const code = main(args);
    const stdout = out.mock.calls.flat().join("\n");
    const stderr = err.mock.calls.flat().join("\n");
    const json: unknown = stdout.startsWith("{") ? JSON.parse(stdout) : null;
    return { code, stdout, stderr, json };
  };
}

export function recordApproval(root: string, base = "HEAD") {
  const output = vi.isMockFunction(console.log)
    ? null
    : vi.spyOn(console, "log").mockImplementation(() => {});
  try {
    if (approve(root, base, true, () => "approve") !== 0)
      throw new Error("Could not record approval.");
  } finally {
    output?.mockRestore();
  }
}

export function cloneRepo(root: string) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "approval-clone-"));
  dirs.push(dir);
  execFileSync("git", ["clone", "-q", root, dir]);
  return dir;
}
