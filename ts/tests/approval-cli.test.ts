import { execFileSync, spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { isatty } from "node:tty";
import { expect, it, vi } from "vitest";
import { APPROVAL_FILE, readApproval } from "../src/approval-record.ts";
import { capture, commit, recordApproval, repo } from "./policy-repo.ts";

it.each(["stdin", "stdout", "both"])(
  "rejects real CLI approval when %s is redirected",
  (redirect) => {
    const root = repo("[ts]");
    fs.writeFileSync(path.join(root, "package.json"), "{}");
    const terminal = fs.openSync("/dev/ptmx", "r+");
    try {
      expect(isatty(terminal)).toBe(true);
      const result = spawnSync(
        process.execPath,
        [path.resolve("dist/cli.js"), "approve", "--base", "HEAD"],
        {
          cwd: root,
          stdio: [
            redirect === "stdout" ? terminal : "pipe",
            redirect === "stdin" ? terminal : "pipe",
            "pipe",
          ],
          ...(redirect === "stdout" ? {} : { input: "approve\n" }),
          encoding: "utf8",
          timeout: 4000,
        },
      );
      expect(result.status).toBe(2);
      expect(result.stderr).toContain("Approval must be recorded by a person at a terminal.");
      expect(fs.existsSync(path.join(root, APPROVAL_FILE))).toBe(false);
    } finally {
      fs.closeSync(terminal);
    }
  },
);

it("prints the same UTF-8 order in the list, review command and record", () => {
  const root = repo('[ts]\nextra_protected_paths=["gates/"]');
  fs.mkdirSync(path.join(root, "gates"));
  const paths = ["gates/Ｚ.sh", "gates/🌻.sh"];
  for (const file of paths) fs.writeFileSync(path.join(root, file), "run");
  const log = vi.spyOn(console, "log").mockImplementation(() => {});
  recordApproval(root);
  expect(readApproval(root, "ts")?.paths).toEqual(paths);
  expect(log.mock.calls.flat().slice(0, 4)).toEqual([
    "added  gates/Ｚ.sh",
    "added  gates/🌻.sh",
    expect.stringMatching(
      /Review with: git --literal-pathspecs -C .* diff --no-relative --ignore-submodules=none HEAD -- 'gates\/Ｚ.sh' 'gates\/🌻.sh'$/,
    ),
    "Read any untracked files directly. Git diff omits them.",
  ]);
});

it("prints a runnable review command for modified paths inside and above a checked member", () => {
  const root = repo();
  const member = path.join(root, "my app");
  fs.mkdirSync(path.join(member, "gates"), { recursive: true });
  fs.writeFileSync(path.join(member, "slop-guard.toml"), '[ts]\nextra_protected_paths=["gates/"]');
  const files = ["../package.json", "gates/a' b", "gates/odd[1]", "gates/é\\name"];
  for (const file of files) fs.writeFileSync(path.join(member, file), "{}\n");
  execFileSync("git", ["add", "."], { cwd: root });
  execFileSync("git", ["-c", "user.name=Test", "-c", "user.email=", "commit", "-qm", "inputs"], {
    cwd: root,
  });
  for (const file of files) fs.writeFileSync(path.join(member, file), "{ }\n");
  execFileSync("git", ["config", "diff.relative", "true"], { cwd: root });
  const log = vi.spyOn(console, "log").mockImplementation(() => {});
  recordApproval(member);
  expect(readApproval(member, "ts")?.paths).toEqual(files);
  const lines = log.mock.calls.flat();
  const review = String(lines[files.length]);
  expect(review).toContain(
    "Review with: git --literal-pathspecs -C '" +
      member +
      "' diff --no-relative --ignore-submodules=none HEAD -- ../package.json",
  );
  expect(review).not.toContain(":(literal)");
  expect(lines[files.length + 1]).toBe("Read any untracked files directly. Git diff omits them.");
  const command = review.slice("Review with: ".length);
  for (const cwd of [root, member]) {
    const diff = execFileSync("sh", ["-c", command], { cwd, encoding: "utf8" });
    expect(diff.match(/^diff --git /gm)).toHaveLength(files.length);
  }
});

it.each(["check", "approve"])(
  "explains the record and interactive requirement in %s help",
  (command) => {
    const { stdout } = capture()([command, "--help"]);
    expect(stdout).toContain("slop-guard.approval");
    expect(stdout).toContain("protected changes");
    expect(stdout).toContain("a person at a terminal");
  },
);

it("removes the approval flag and input from the TypeScript composite action", () => {
  const action = fs.readFileSync("action.yml", "utf8");
  expect(action).toContain("protect-configs:");
  expect(action).not.toMatch(/allow[-_]config[-_]changes/i);
});

it("reviews a leading colon literally without expanding a pathspec", () => {
  const root = repo('[ts]\nextra_protected_paths=[":gate/"]');
  fs.mkdirSync(path.join(root, ":gate"));
  const file = ":gate/input";
  fs.writeFileSync(path.join(root, file), "before\n");
  commit(root);
  fs.writeFileSync(path.join(root, file), "after\n");
  const log = vi.spyOn(console, "log").mockImplementation(() => {});
  recordApproval(root);
  const review = String(log.mock.calls.flat()[1]);
  expect(review).toBe(
    "Review with: git --literal-pathspecs -C " +
      root +
      " diff --no-relative --ignore-submodules=none HEAD -- ':gate/input'",
  );
  const diff = execFileSync("sh", ["-c", review.slice("Review with: ".length)], {
    encoding: "utf8",
  });
  expect(diff).toMatch(/^diff --git .*:gate\/input .*:gate\/input$/m);
  expect(diff).toContain("-before\n+after");
});
