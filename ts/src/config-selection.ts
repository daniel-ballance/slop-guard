import {
  APPROVAL_FILE,
  approvalFor,
  comparePaths,
  matchesApproval,
  readApproval,
} from "./approval-record.ts";
import { approvalObjects } from "./approval-blobs.ts";
import { approvalRootFiles, diskVisibility, diskExclusions } from "./files-visibility.ts";
import { checkProtectedConfigChanges } from "./checks/protected-changes.ts";
import fs from "node:fs";
import path from "node:path";
import {
  findAncestorPolicyRoot,
  loadConfig,
  loadWorkingConfig,
  type SlopGuardConfig,
} from "./config.ts";
import { dirExists } from "./workspaces.ts";
import { findUnscannedCodeFiles } from "./unscanned.ts";
import { createFinding, type Finding } from "./findings.ts";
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
  checkLocalRoot(root);
  if (options.baseRef == null) {
    if (options.protectConfigs) {
      throw new GitTrustError("--protect-configs requires --base <git-ref>.");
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

function checkLocalRoot(root: string) {
  if (!fs.existsSync(path.join(root, "slop-guard.toml"))) {
    const ancestor = findAncestorPolicyRoot(root);
    if (ancestor)
      throw new Error(
        "No local policy. Run check from the enclosing policy or workspace root: " + ancestor,
      );
  }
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

function loadBase(root: string, ref: string) {
  const base = loadConfig(root, ref);
  const commit = base.policySha;
  if (!commit) throw new GitTrustError("Expected a verified --base commit.");
  checkEnclosingPolicy(root, commit);
  return {
    base,
    commit,
    baseSha: resolveMergeBase(root, commit),
    visibility: diskVisibility(root, commit),
    objects: approvalObjects(root, commit),
  };
}

type Base = ReturnType<typeof loadBase>;

function rootKinds(side: SlopGuardConfig, head: SlopGuardConfig) {
  const kinds = new Map<string, "source" | "test" | "source+test">();
  if (!side.hasTsPolicy && head.hasTsPolicy) return kinds;
  if (!head.hasExplicitSourceRoots) {
    for (const dir of side.sourceRoots) kinds.set(dir, "source");
  }
  if (!head.hasExplicitTestRoots) {
    for (const dir of new Set(side.testRoots))
      kinds.set(dir, kinds.has(dir) ? "source+test" : "test");
  }
  return kinds;
}

function rootRows(base: SlopGuardConfig, config: SlopGuardConfig) {
  const before = rootKinds(base, config);
  const after = rootKinds(config, config);
  const rows = [];
  for (const dir of new Set([...before.keys(), ...after.keys()])) {
    const previous = before.get(dir) ?? "-";
    const current = after.get(dir) ?? "-";
    if (previous !== current) rows.push({ path: dir + "/", base: previous, head: current });
  }
  return rows;
}

function fullDiff(
  root: string,
  { base, commit, visibility, objects }: Base,
  mode: "check" | "approve",
) {
  const files = approvalRootFiles(root, visibility, objects.submodules);
  const head = loadWorkingConfig(root, {
    submodules: objects.submodules,
    inferenceFiles: files,
    workspaceLogLevel: mode === "check" ? "error" : "warn",
  });
  const config = approvedConfig(root, base, head, files);
  const { rows } = checkProtectedConfigChanges(root, commit, base, {
    protectConfigs: true,
    visibility,
    objects,
    head: config,
  });
  const changes = [...rows, ...rootRows(base, config)].toSorted((a, b) =>
    comparePaths(a.path, b.path),
  );
  return { config, changes };
}

export function changesToApprove(root: string, ref: string) {
  checkLocalRoot(root);
  return fullDiff(root, loadBase(root, ref), "approve").changes;
}

function recordFinding(message: string) {
  return createFinding({
    rule: "protected-config-modified",
    path: APPROVAL_FILE,
    line: 1,
    blocking: true,
    message,
  });
}

function approvedConfig(
  root: string,
  base: SlopGuardConfig,
  head: SlopGuardConfig,
  files: readonly string[],
) {
  if (head.hasExplicitSourceRoots || base.hasExplicitSourceRoots) return head;
  const retained = base.sourceRoots.filter((dir) => dirExists(root, dir, files));
  return { ...head, sourceRoots: [...new Set([...retained, ...head.sourceRoots])].toSorted() };
}

function verificationDiff(root: string, context: Base) {
  const { LOG_STREAM, LOG_TOKENS, NODE_DEBUG } = process.env;
  if (!LOG_STREAM && !LOG_TOKENS && !/\bsemver\b/i.test(NODE_DEBUG ?? ""))
    return fullDiff(root, context, "check");
  const { log, dir, error } = console;
  try {
    console.log = console.dir = console.error = () => {};
    return fullDiff(root, context, "check");
  } finally {
    Object.assign(console, { log, dir, error });
  }
}

function checkApproval(root: string, context: Base, changes: readonly Finding[]) {
  const denied = (message?: string) => ({
    approved: null,
    blocking: message && changes.length ? [...changes, recordFinding(message)] : changes,
  });
  let record;
  try {
    record = readApproval(root, "ts");
  } catch {
    return denied(
      "The approval record cannot be read. Check the TOML and the [ts] digest and paths.",
    );
  }
  if (!record) return denied();
  try {
    const { config, changes: rows } = verificationDiff(root, context);
    const moved = movedOnBase(root, context, rows);
    const mismatch =
      "slop-guard.approval records approval of a different set of changes. It may be left over from an earlier change or predate a later edit. " +
      (moved.length
        ? "The base changed " + moved.join(", ") + " since this branch diverged. "
        : "") +
      "An owner must review the listed paths, run slop-guard-ts approve --base <ref> at a terminal to replace it, and commit slop-guard.approval.";
    const expected = approvalFor(rows);
    const required = changes.map((change) => change.path);
    if (!matchesApproval(record, expected, required))
      return denied(changes.every((f) => f.reason === "upstream_only") ? undefined : mismatch);
    return { approved: { config, paths: expected.paths }, blocking: [] };
  } catch {
    return denied();
  }
}

function movedOnBase(root: string, context: Base, rows: readonly { path: string; base: string }[]) {
  if (context.baseSha === context.commit || !rows.length) return [];
  const forked = approvalObjects(root, context.baseSha).rows(rows.map((row) => row.path));
  return rows.filter((row, i) => forked[i] && forked[i].base !== row.base).map((row) => row.path);
}

function describeChanges(
  root: string,
  context: Base,
  findings: readonly Finding[],
  rows: readonly { path: string; base: string; head: string }[],
) {
  const ancestor =
    context.baseSha !== context.commit && rows.length
      ? approvalObjects(root, context.baseSha).rows(rows.map((row) => row.path))
      : [];
  return rows.flatMap((row, i) => {
    const f = findings[i];
    if (!f) return [];
    const change = row.base === "-" ? "added" : row.head === "-" ? "removed" : "modified";
    if (ancestor[i]?.base === row.head)
      return [
        {
          ...f,
          change,
          reason: "upstream_only",
          message:
            "This path changed only on the target branch. Your copy matches the common ancestor. Sync your branch and rerun the check.",
        },
      ];
    return [{ ...f, change, reason: "protected_change" }];
  });
}

const policyInput = (f: Finding) =>
  f.reason === "protected_change" && ["slop-guard.toml", "waivers.toml"].includes(f.path);

function proposedPolicy(root: string, findings: readonly Finding[]) {
  if (!findings.some(policyInput)) return findings;
  try {
    loadConfig(root);
    return findings;
  } catch (error: unknown) {
    return findings.map((f) =>
      policyInput(f)
        ? {
            ...f,
            reason: "invalid_proposal",
            message:
              "Proposed policy is invalid. " + String(error) + ". Fix it before owner review.",
          }
        : f,
    );
  }
}

function selectBase(root: string, ref: string, options: CheckOptions) {
  const context = loadBase(root, ref);
  const { base, commit, baseSha } = context;
  const { findings, rows } = checkProtectedConfigChanges(root, commit, base, {
    protectConfigs: Boolean(options.protectConfigs),
    visibility: context.visibility,
    objects: context.objects,
    head: null,
  });
  const changes = describeChanges(root, context, findings, rows);
  const { approved, blocking } = checkApproval(root, context, changes);
  const config = approved?.config ?? base;
  const visibility = approved ? diskVisibility(root, commit, true) : context.visibility;
  const policy: PolicySelection = {
    config,
    baseSha,
    policySha: approved ? null : commit,
    policySource: approved ? "head" : "base",
    configChangesAllowed: approved?.paths ?? [],
    basePolicyMissing: !base.hasTsPolicy,
  };
  const uncovered = uncoveredChanges(
    root,
    baseSha,
    config,
    diskExclusions(root, config, visibility),
  );
  return { policy, blocking: [...proposedPolicy(root, blocking), ...uncovered], visibility };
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
