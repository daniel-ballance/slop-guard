import { DEPENDENCY_SEGMENTS } from "./config-defaults.ts";
import { isUnderAny, type SlopGuardConfig } from "./config.ts";
import { ignoredUntrackedPaths } from "./git.ts";

/**
 * Never let a dependency name or an exclude prefix hide tracked content.
 */
export function diskExclusions(root: string, config: SlopGuardConfig) {
  const ignored = ignoredUntrackedPaths(root);
  return (rel: string): boolean => {
    const parts = rel.split("/");
    if (parts.includes(".git")) return true;
    if (!ignored.has(rel)) return false;
    return (
      parts.some((segment) => DEPENDENCY_SEGMENTS.has(segment)) ||
      isUnderAny(rel, config.excludePaths)
    );
  };
}
