import { checkProtectedConfigChanges } from "./checks/configs.ts";
import { loadConfig, type SlopGuardConfig } from "./config.ts";
import { findUnscannedCodeFiles } from "./unscanned.ts";
import { createFinding } from "./findings.ts";
import { GitTrustError, resolveMergeBase, gitDiffChangedPaths, listGitTreeFiles } from "./git.ts";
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
    return { policy, blocking: [] };
  }
  return selectBase(root, options.baseRef, options);
}

function selectBase(root: string, ref: string, options: CheckOptions) {
  const base = loadConfig(root, ref);
  const commit = base.policySha;
  if (!commit) throw new GitTrustError("Expected a verified --base commit.");
  const baseSha = resolveMergeBase(root, commit);
  const changes = checkProtectedConfigChanges(
    root,
    commit,
    base,
    Boolean(options.protectConfigs || options.allowConfigChanges),
  );
  const approved = options.allowConfigChanges === true && changes.length > 0;
  const config = approved ? loadConfig(root) : base;
  const allowed = new Set(approved ? changes.map((change) => change.path) : []);
  if (approved && config.protectedPaths.some((file) => !base.protectedPaths.includes(file))) {
    for (const change of checkProtectedConfigChanges(root, commit, config, true))
      allowed.add(change.path);
  }
  const policy: PolicySelection = {
    config,
    baseSha,
    policySha: approved ? null : commit,
    policySource: approved ? "head" : "base",
    configChangesAllowed: [...allowed].toSorted(),
    basePolicyMissing: !base.hasTsPolicy,
  };
  const blocking = approved ? [] : [...changes];
  blocking.push(...uncoveredChanges(root, baseSha, config));
  return { policy, blocking };
}

function uncoveredChanges(root: string, baseSha: string, config: SlopGuardConfig) {
  const blocking = [];
  const changed = new Set(gitDiffChangedPaths(root, baseSha).scoped);
  const tracked = new Set(listGitTreeFiles(root, baseSha));
  for (const file of findUnscannedCodeFiles(root, config)) {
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
