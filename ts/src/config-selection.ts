import fs from "node:fs";
import path from "node:path";
import { findAncestorPolicyRoot, loadConfig, type SlopGuardConfig } from "./config.ts";
import { diskExclusions, diskVisibility } from "./files-visibility.ts";
import { createFinding } from "./findings.ts";
import { gitDiffChangedPaths, listGitTreeFiles, resolveMergeBase, revParseCommit } from "./git.ts";
import { detectPolicyWeakenings } from "./policy-diff.ts";
import type { CheckOptions } from "./ratchet.ts";
import { findUnscannedCodeFiles } from "./unscanned.ts";

export interface PolicySelection {
  readonly config: SlopGuardConfig;
  readonly baseSha: string | null;
  readonly policySha: string | null;
  readonly policySource: "worktree";
  readonly policyWeakenings: readonly string[];
}

function checkLocalRoot(root: string) {
  if (!fs.existsSync(path.join(root, "slop-guard.toml"))) {
    const ancestor = findAncestorPolicyRoot(root);
    if (ancestor)
      throw new Error(
        "No local policy. Run check from the enclosing policy or workspace root: " + ancestor,
      );
  }
}

function uncoveredChanges(
  root: string,
  baseSha: string,
  config: SlopGuardConfig,
  excluded: (file: string) => boolean,
) {
  const blocking = [];
  const changed = new Set(gitDiffChangedPaths(root, baseSha).scoped);
  const tracked = new Set(listGitTreeFiles(root, baseSha));
  for (const file of findUnscannedCodeFiles(root, config, excluded)) {
    if (!changed.has(file) && tracked.has(file)) continue;
    blocking.push(
      createFinding({
        rule: "missing-src-tree",
        path: file,
        line: 1,
        blocking: true,
        message: `Changed code '${file}' is outside configured source and test roots. Add its root to source_roots or test_roots in slop-guard.toml.`,
      }),
    );
  }
  return blocking;
}

/**
 * Load working-tree policy and, when `--base` is supplied, resolve merge base and weakening notices.
 */
export function selectPolicy(
  root: string,
  local: SlopGuardConfig | undefined,
  options: CheckOptions,
) {
  checkLocalRoot(root);
  const config = local ?? loadConfig(root);
  if (options.baseRef == null) {
    const policy: PolicySelection = {
      config,
      baseSha: null,
      policySha: null,
      policySource: "worktree",
      policyWeakenings: [],
    };
    return { policy, blocking: [], visibility: undefined };
  }
  const commit = revParseCommit(root, options.baseRef);
  const baseSha = resolveMergeBase(root, commit);
  const policyWeakenings = detectPolicyWeakenings(root, commit, config);
  const visibility = diskVisibility(root, null);
  const policy: PolicySelection = {
    config,
    baseSha,
    policySha: commit,
    policySource: "worktree",
    policyWeakenings,
  };
  const uncovered = uncoveredChanges(
    root,
    baseSha,
    config,
    diskExclusions(root, config, visibility),
  );
  return { policy, blocking: uncovered, visibility };
}
