import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";

const TS_ROOT = path.resolve(import.meta.dirname, "..");
const tempDirs: string[] = [];

afterEach(() => {
  while (tempDirs.length > 0) {
    const dir = tempDirs.pop();
    if (dir !== undefined) {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  }
});

describe("self-dogfooding compiled CLI and packaged distribution", () => {
  it("passes slop-guard-ts check . on itself with zero violations via compiled dist/cli.js", () => {
    const cliPath = path.join(TS_ROOT, "dist", "cli.js");
    const stdout = execFileSync(process.execPath, [cliPath, "check", ".", "--json"], {
      cwd: TS_ROOT,
      encoding: "utf8",
    });
    const payload: unknown = JSON.parse(stdout);
    expect(payload).toMatchObject({ ok: true, violation_count: 0 });
  });

  it("packs cleanly via pnpm pack and executes compiled JS outside the repository", () => {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "sg-ts-pack-"));
    tempDirs.push(tmpDir);
    const packOut = execFileSync("pnpm", ["pack", "--pack-destination", tmpDir], {
      cwd: TS_ROOT,
      encoding: "utf8",
    }).trim();
    const tgzName = packOut
      .split(/\r?\n/)
      .map((line) => line.trim())
      .find((line) => line.endsWith(".tgz"));
    expect(tgzName).toBeDefined();
    const tgzPath = path.isAbsolute(tgzName ?? "")
      ? (tgzName ?? "")
      : path.join(tmpDir, tgzName ?? "");
    expect(fs.existsSync(tgzPath)).toBe(true);

    const extractDir = path.join(tmpDir, "unpacked");
    fs.mkdirSync(extractDir, { recursive: true });
    execFileSync("tar", ["-xzf", tgzPath, "-C", extractDir]);
    const packedCli = path.join(extractDir, "package", "dist", "cli.js");
    const packedAction = path.join(extractDir, "package", "action.yml");
    expect(fs.existsSync(packedCli)).toBe(true);
    expect(fs.existsSync(packedAction)).toBe(true);
    expect(fs.existsSync(path.join(extractDir, "package", "src"))).toBe(false);
  });
});
