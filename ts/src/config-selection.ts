import { diskVisibility, diskExclusions } from "./files-visibility.ts";
import { checkProtectedConfigChanges } from "./checks/protected-changes.ts";
import fs from "node:fs";
import path from "node:path";
import { findAncestorPolicyRoot, loadConfig, type SlopGuardConfig } from "./config.ts";
import { findUnscannedCodeFiles } from "./unscanned.ts";
import { createFinding } from "./findings.ts";
import {
  getGitPrefix,
  gitShowOptionalAtRepoRoot,
  GitTrustError,
  resolveMergeBase,
  gitDiffChangedPaths,
  listGitTreeFiles,
} from "./git.ts";
import type { CheckOptions } from "./ratchet.ts";

export interface PolicySelection {
  readonly config: SlopGuardConfig;
  readonly baseSha: string | null;
  readonly policySha: string | null;
  readonly policySource: "worktree" | "base" | "head";
  readonly configChangesAllowed: readonly string[];
  readonly basePolicyMissing: boolean;
}

/**
 * Resolve the requested commit once for policy, independently of the merge base for debt.
 */
export function selectPolicy(
  root: string,
  local: SlopGuardConfig | undefined,
  options: CheckOptions,
) {
  if (!fs.existsSync(path.join(root, "slop-guard.toml"))) {
    const ancestor = findAncestorPolicyRoot(root);
    if (ancestor)
      throw new Error(
        "No local policy. Run check from the enclosing policy or workspace root: " + ancestor,
      );
  }
  if (options.baseRef == null) {
    if (options.protectConfigs || options.allowConfigChanges) {
      throw new GitTrustError(
        "--protect-configs and --allow-config-changes require --base <git-ref>.",
      );
    }
    const policy: PolicySelection = {
      config: local ?? loadConfig(root),
      baseSha: null,
      policySha: null,
      policySource: "worktree",
      configChangesAllowed: [],
      basePolicyMissing: false,
    };
    return { policy, blocking: [], visibility: undefined };
  }
  return selectBase(root, options.baseRef, options);
}

function checkEnclosingPolicy(root: string, commit: string) {
  if (fs.existsSync(path.join(root, "slop-guard.toml"))) return;
  const prefix = getGitPrefix(root);
  if (!prefix) return;
  const parts = prefix.split("/");
  let parent = fs.realpathSync(root);
  while (parts.length) {
    parent = path.dirname(parent);
    parts.pop();
    const file = [...parts, "slop-guard.toml"].join("/");
    if (gitShowOptionalAtRepoRoot(root, commit, file) !== null)
      throw new GitTrustError("Run check from the enclosing base policy root: " + parent);
  }
}

function selectBase(root: string, ref: string, options: CheckOptions) {
  const base = loadConfig(root, ref);
  const commit = base.policySha;
  if (!commit) throw new GitTrustError("Expected a verified --base commit.");
  checkEnclosingPolicy(root, commit);
  const baseSha = resolveMergeBase(root, commit);
  const head = options.allowConfigChanges ? loadConfig(root) : null;
  const visibility = diskVisibility(root, commit, !!head);
  const changes = checkProtectedConfigChanges(root, commit, base, {
    protectConfigs: Boolean(options.protectConfigs || head),
    visibility,
    head,
  });
  const allowed = new Set(head ? changes.map((change) => change.path) : []);
  const approved = head !== null && allowed.size > 0;
  const config = approved ? head : base;
  const policy: PolicySelection = {
    config,
    baseSha,
    policySha: approved ? null : commit,
    policySource: approved ? "head" : "base",
    configChangesAllowed: [...allowed].toSorted(),
    basePolicyMissing: !base.hasTsPolicy,
  };
  const blocking = approved ? [] : [...changes];
  blocking.push(
    ...uncoveredChanges(root, baseSha, config, diskExclusions(root, config, visibility)),
  );
  return { policy, blocking, visibility };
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
        message: `Changed code '${file}' is outside trusted source and test roots. Add its root in a reviewed policy change.`,
      }),
    );
  }
  return blocking;
}
