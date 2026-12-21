import path from "node:path";
import { isUnderAny, loadConfig } from "./config.ts";
import { diskReader } from "./config-paths.ts";
import { GitTrustError, isGitRepo, runGit } from "./git.ts";
import { LocalImports } from "./checks/local-imports.ts";
import { manifests, type Manifest } from "./checks/manifests.ts";
import { collectModuleSpecifiers } from "./checks/module-specifiers.ts";
import { parseSource } from "./syntax.ts";

const tools =
  /(?:^|\/)(?:\.oxlintrc\.jsonc?|\.prettierignore|(?:eslint|vite|vitest|prettier)\.config\.[cm]?[jt]s|tsconfig(?:\.[^/]*)?\.json)$/;
const rootTools =
  /^(?:biome\.jsonc?|\.(?:prettierrc|eslintrc)(?:\.(?:json|ya?ml|[cm]?[jt]s))?|\.eslintignore|\.oxfmtrc\.jsonc?|oxlint\.config\.[cm]?[jt]s|oxlint\.json)$/;
const code = /\.[cm]?[jt]sx?$/;

function compilerExclusions(list: readonly Manifest[]) {
  const paths: string[] = [];
  for (const { dir, file, data } of list) {
    if (path.posix.basename(file) !== "tsconfig.json") continue;
    const exclude = data["exclude"];
    if (!Array.isArray(exclude)) continue;
    for (const entry of exclude) {
      if (typeof entry === "string" && !entry.includes("*"))
        paths.push(path.posix.join(dir, entry));
    }
  }
  return paths;
}

function rawAssets(
  files: Set<string>,
  list: readonly Manifest[],
  read: ReturnType<typeof diskReader>,
) {
  const excluded = compilerExclusions(list);
  const assets = new Set<string>();
  if (!excluded.length) return assets;
  for (const file of files) {
    if (!code.test(file)) continue;
    const text = read(file);
    if (!text?.includes("?raw")) continue;
    for (const { spec } of collectModuleSpecifiers(parseSource(file, text))) {
      if (!spec.startsWith(".") || !spec.endsWith("?raw")) continue;
      const target = path.posix.join(path.posix.dirname(file), spec.slice(0, -4));
      if (files.has(target) && isUnderAny(target, excluded)) assets.add(target);
    }
  }
  return assets;
}

/**
 * Only suggest exact tracked inputs in a newly generated policy for owner review.
 */
export function initialInventory(root: string) {
  const config = loadConfig(root);
  const read = diskReader(root);
  if (!isGitRepo(root)) return { sources: [], configs: [], declarations: [] };
  const index = runGit(root, ["ls-files", "-z"]);
  if (!index.ok) throw new GitTrustError("Failed to inventory tracked files: " + index.stderr);
  const tracked = index.stdout;
  const files = new Set(tracked.split("\0").filter((f) => f && !/[\\*?{}[\]]/.test(f)));
  const list = manifests(config, read);
  const assets = rawAssets(files, list, read);
  const declarations = [...assets].filter((f) => /\.d\.[cm]?ts$/.test(f));
  const configs = [...files].filter(
    (file) =>
      !config.allowedToolConfigs.includes(file) &&
      (tools.test(file) ||
        rootTools.test(file) ||
        (assets.has(file) && file.endsWith("/package.json"))) &&
      read(file) !== null,
  );
  const outside = new Set(
    [...files].filter(
      (f) =>
        code.test(f) &&
        !isUnderAny(f, [...config.sourceRoots, ...config.testRoots]) &&
        !config.allowedToolConfigs.includes(f) &&
        !configs.includes(f),
    ),
  );
  const entries = new LocalImports(outside, list, list).entries();
  const sources = [...entries.keys()].filter((file) => outside.has(file) && read(file) !== null);
  return { sources, configs, declarations };
}
