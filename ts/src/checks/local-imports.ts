import path from "node:path";
import { isRecord } from "../syntax.ts";
import type { Manifest } from "./manifests.ts";
import { collectModuleSpecifiers, type SpecifierRef } from "./module-specifiers.ts";
import type { ParsedSource } from "../syntax.ts";

const posix = path.posix;
const extensions = [".ts", ".tsx", ".cts", ".mts", ".js", ".jsx", ".cjs", ".mjs", ".svelte"];
const substitutes = new Map([
  [".js", [".ts", ".tsx", ".d.ts"]],
  [".jsx", [".tsx", ".d.ts"]],
  [".mjs", [".mts", ".d.mts"]],
  [".cjs", [".cts", ".d.cts"]],
]);

function decoded(raw: string) {
  const start = raw.startsWith("#") ? 1 : 0;
  const bare = raw.slice(0, start) + (raw.slice(start).split(/[?#]/)[0] ?? "");
  try {
    return decodeURIComponent(bare).replaceAll("\\", "/");
  } catch {
    return bare;
  }
}

function candidates(base: string) {
  const ext = posix.extname(base);
  const possible = [base];
  for (const sub of substitutes.get(ext) ?? []) possible.push(base.slice(0, -ext.length) + sub);
  if (!extensions.includes(ext))
    for (const suffix of extensions)
      possible.push(base + suffix, posix.join(base, "index" + suffix));
  return possible;
}

function strings(value: unknown): string[] {
  if (typeof value === "string") return [value];
  if (isRecord(value) || Array.isArray(value)) return Object.values(value).flatMap(strings);
  return [];
}

function mapped(table: unknown, key: string): string[] {
  if (
    !isRecord(table) ||
    !Object.keys(table).some(
      (k) => k.startsWith(".") || k.startsWith("#") || k.includes("*") || k === key,
    )
  ) {
    return key === "." ? strings(table) : [];
  }
  const result: string[] = [];
  for (const [pattern, targets] of Object.entries(table)) {
    if (pattern === key) result.push(...strings(targets));
    else if (pattern.includes("*")) {
      const [prefix = "", suffix = ""] = pattern.split("*");
      if (key.startsWith(prefix) && key.endsWith(suffix)) {
        const part = key.slice(prefix.length, key.length - suffix.length);
        for (const target of strings(targets)) result.push(target.replaceAll("*", () => part));
      }
    }
  }
  return result;
}

function compilerBases(m: Manifest, spec: string) {
  const opts = m.data["compilerOptions"];
  if (!isRecord(opts)) return [];
  const base = opts["baseUrl"];
  const dir = typeof base === "string" ? posix.join(m.dir, base) : m.dir;
  const result = mapped(opts["paths"], spec).map((p) => posix.join(dir, decoded(p)));
  if (typeof base === "string") result.push(posix.join(dir, spec));
  return result;
}

function packageBases(m: Manifest, spec: string) {
  const name = m.data["name"];
  if (typeof name !== "string" || (spec !== name && !spec.startsWith(name + "/"))) return [];
  const key = "." + spec.slice(name.length);
  const entries = mapped(m.data["exports"], key);
  if (key === ".") {
    for (const field of ["main", "module", "types", "typings", "browser"])
      entries.push(...strings(m.data[field]));
  }
  entries.push(key);
  return entries.map((p) => posix.join(m.dir, decoded(p)));
}

function applies(dir: string, importer: string) {
  return dir === "." || importer.startsWith(dir + "/");
}

function roots(importer: string, spec: string, list: readonly Manifest[]) {
  if (spec.startsWith(".")) return [posix.join(posix.dirname(importer), spec)];
  if (spec.startsWith("node:")) return [];
  const result: string[] = [];
  for (const m of list) {
    if (applies(m.scope, importer)) result.push(...compilerBases(m, spec));
    result.push(...packageBases(m, spec));
  }
  if (spec.startsWith("@/")) result.push(posix.join("src", spec.slice(2)));

  return result;
}

function localBases(
  importer: string,
  spec: string,
  list: readonly Manifest[],
  external: Set<string>,
) {
  const result = roots(importer, spec, list);
  if (!spec.startsWith("#")) return result;
  for (const m of list) {
    if (!applies(m.dir, importer)) continue;
    for (const target of mapped(m.data["imports"], spec)) {
      const resolved = decoded(target);
      if (!resolved.startsWith(".")) external.add(resolved);
      result.push(...roots(m.file, resolved, list));
    }
  }
  return result;
}

export interface Edge extends SpecifierRef {
  readonly targets: readonly string[];
  readonly possible: readonly string[];
  readonly externalTargets: readonly string[];
  readonly local: boolean;
  readonly trustedTarget: boolean;
}

function packageEntries(data: Record<string, unknown>) {
  const entries = ["exports", "bin", "main", "types", "typings", "module", "browser"].flatMap((k) =>
    strings(data[k]),
  );
  if (isRecord(data["pi"])) entries.push(...strings(data["pi"]["extensions"]));
  return entries;
}

function matches(file: string, pattern: string) {
  return file === pattern || file.startsWith(pattern + "/") || posix.matchesGlob(file, pattern);
}

export class LocalImports {
  readonly #files: ReadonlySet<string>;
  readonly #byName = new Map<string, string[]>();
  readonly #manifests: readonly Manifest[];
  readonly #policy: readonly Manifest[];
  readonly #edges = new Map<string, readonly Edge[]>();
  readonly #extra: ((file: string) => boolean) | undefined;
  constructor(
    files: ReadonlySet<string>,
    policy: readonly Manifest[],
    list: readonly Manifest[],
    extra?: (file: string) => boolean,
  ) {
    this.#extra = extra;
    this.#files = files;
    for (const file of files) {
      const lower = file.toLowerCase();
      const names = this.#byName.get(lower) ?? [];
      names.push(file);
      this.#byName.set(lower, names);
    }
    this.#policy = policy;
    this.#manifests = list === policy ? policy : [...policy, ...list];
  }

  resolve(importer: string, raw: string) {
    const spec = decoded(raw);
    const external = new Set<string>();
    const variants = (base: string) => {
      const ext = posix.extname(base).toLowerCase();
      return ext && !extensions.includes(ext) && this.#extra?.(base) ? [base] : candidates(base);
    };
    const trusted = localBases(importer, spec, this.#policy, external).flatMap(variants);
    const possible = new Set(trusted);
    if (this.#manifests !== this.#policy) {
      for (const p of localBases(importer, spec, this.#manifests, external).flatMap(variants))
        possible.add(p);
    }
    if (spec.startsWith("#") && !possible.size)
      for (const p of candidates(posix.join("src", spec.slice(1)))) possible.add(p);
    const targets = [...new Set([...possible].flatMap((p) => this.localFiles(p)))];
    const local = spec.startsWith(".") || spec.startsWith("#") || spec.startsWith("@/");
    const trustedTarget = trusted.some((p) => this.localFiles(p).length > 0);
    return {
      externalTargets: [...external],
      possible: [...new Set([...possible, ...targets])],
      targets,
      local,
      trustedTarget,
    };
  }

  private localFiles(file: string) {
    const names = this.#byName.get(file.toLowerCase());
    if (names) return names;
    if (!extensions.includes(posix.extname(file).toLowerCase())) return [];
    return this.#extra?.(file) ? [file] : [];
  }

  edges(parsed: ParsedSource): readonly Edge[] {
    let result = this.#edges.get(parsed.relPath);
    if (!result) {
      result = collectModuleSpecifiers(parsed).map((ref) =>
        Object.assign(this.resolve(parsed.relPath, ref.spec), ref),
      );
      this.#edges.set(parsed.relPath, result);
    }
    return result;
  }

  entries() {
    const result = new Map<string, string>();
    for (const { data, file, dir } of this.#manifests) {
      if (posix.basename(file) !== "package.json") continue;
      for (const raw of packageEntries(data)) {
        const target = posix.join(dir, decoded(raw));
        if (target === ".." || target.startsWith("../")) {
          result.set(target, file);
          continue;
        }
        for (const p of candidates(target).flatMap((t) => this.#byName.get(t.toLowerCase()) ?? []))
          result.set(p, file);
        if (raw.includes("*")) this.includeExport(result, file, target);
      }
      for (const p of this.shipped(data, dir)) result.set(p, file);
    }
    return result;
  }
  private shipped(data: Record<string, unknown>, dir: string) {
    const shipped = new Set<string>();
    for (const item of strings(data["files"])) {
      const exclude = item.startsWith("!");
      const pattern = posix.join(dir, exclude ? item.slice(1) : item).replace(/\/$/, "");
      for (const p of this.#files) {
        if (!matches(p, pattern)) continue;
        if (exclude) shipped.delete(p);
        else shipped.add(p);
      }
    }
    return shipped;
  }
  private includeExport(result: Map<string, string>, file: string, pattern: string) {
    const [prefix = "", suffix = ""] = pattern.split("*");
    for (const p of this.#files)
      if (p.startsWith(prefix) && p.endsWith(suffix)) result.set(p, file);
  }
}
