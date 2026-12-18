import { DEPENDENCY_SEGMENTS } from "./config-defaults.ts";
import { isUnderAny, type SlopGuardConfig } from "./config.ts";
import { ignoredUntrackedPaths } from "./git.ts";

/**
 * Explicit policy exclusions apply everywhere. Only implicit dependency pruning needs Git.
 */
export function diskExclusions(root: string, config: SlopGuardConfig) {
  const ignored = ignoredUntrackedPaths(root);
  return (rel: string): boolean => {
    const parts = rel.split("/");
    if (parts.includes(".git") || isUnderAny(rel, config.excludePaths)) return true;
    return (
      (ignored === null || ignored.has(rel)) &&
      parts.some((segment) => DEPENDENCY_SEGMENTS.has(segment))
    );
  };
}
