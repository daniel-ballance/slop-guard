/**
 * Quarantined shim validation: placement, barrel-only index.ts, metadata tags, and lockfile retirement.
 */

import path from "node:path";
import semver from "semver";
import { isUnderAny, isValidIsoDate, normalizeRelPath, type SlopGuardConfig } from "../config.ts";
import { createFinding, type Finding } from "../findings.ts";
import {
  getNodeArrayProp,
  getNodeProp,
  offsetToLine,
  staticStringValue,
  type ParsedSource,
} from "../syntax.ts";
import { expandTsTargetCandidates } from "./imports.ts";
import { resolveInstalledPackageVersion, type LockfileSnapshot } from "./lockfile.ts";

const SHIM_TAG_RE = /SHIM\(([^)\s]+)\):[ \t]*([^\r\n]+)/;
const REMOVE_WHEN_RE = /Remove\s+when:[ \t]*([^\r\n]+)/i;
const REMOVE_DATE_RE = /^review-by:\s*(\d{4}-\d{2}-\d{2})$/i;
const REMOVE_PKG_RE = /^(@?[A-Za-z0-9_.-]+(?:\/[A-Za-z0-9_.-]+)?)\s*(>=|>)\s*([^\s,;]+)$/;
const PLACEHOLDER_RE = /\b(?:tbd|todo|later|fixme|soon|idk|n\/a|temp|temporary)\b|^\?+$|^\.+$/i;
const MAX_REVIEW_HORIZON_DAYS = 365;

function extractLeadingJsDoc(parsed: ParsedSource): string | null {
  for (const comment of parsed.comments) {
    if (comment.type !== "Block" || !comment.value.startsWith("*")) {
      continue;
    }
    const prefix = parsed.text.slice(0, comment.start).replace(/^#![^\r\n]*\r?\n?/, "");
    if (prefix.trim().length === 0) {
      return comment.value
        .split(/\r?\n/)
        .map((line) => line.replace(/^\s*\*+\s?/, "").trim())
        .join("\n");
    }
  }
  return null;
}

function checkShimBarrelIndex(parsed: ParsedSource, config: SlopGuardConfig): readonly Finding[] {
  const findings: Finding[] = [];
  const barrelDir = path.posix.dirname(normalizeRelPath(parsed.relPath));
  for (const stmt of getNodeArrayProp(parsed.program, "body")) {
    const line = offsetToLine(parsed.lineStarts, stmt.start ?? 0);
    if (stmt.type !== "ExportNamedDeclaration" && stmt.type !== "ExportAllDeclaration") {
      findings.push(
        createFinding({
          rule: "shim-index-exports-only",
          path: parsed.relPath,
          line,
          message:
            "Shim barrel `index.ts` may only contain local re-exports (`export ... from './...'`).",
        }),
      );
      continue;
    }
    const spec = staticStringValue(getNodeProp(stmt, "source"));
    const resolved =
      spec !== null && spec.startsWith("./")
        ? normalizeRelPath(path.posix.normalize(path.posix.join(barrelDir, spec)))
        : null;
    const inShims =
      resolved !== null &&
      expandTsTargetCandidates(resolved).some((candidate) =>
        isUnderAny(candidate, config.shimPaths),
      );
    if (!inShims) {
      findings.push(
        createFinding({
          rule: "shim-index-exports-only",
          path: parsed.relPath,
          line,
          symbol: spec ?? "<local>",
          message:
            "Shim barrel `index.ts` may only re-export sibling `./...` modules inside `shim_paths`.",
        }),
      );
    }
  }
  return findings;
}

interface PackageRemoveContext {
  readonly parsed: ParsedSource;
  readonly shimPkg: string;
  readonly targetPkg: string;
  readonly operator: string;
  readonly rawVer: string;
  readonly lockfile: LockfileSnapshot;
}

function evaluatePackageRemoveWhen(ctx: PackageRemoveContext): Finding | null {
  const { parsed, shimPkg, targetPkg, operator, rawVer, lockfile } = ctx;
  if (targetPkg !== shimPkg) {
    return createFinding({
      rule: "shim-package-mismatch",
      path: parsed.relPath,
      line: 1,
      symbol: targetPkg,
      message: `Remove-when package '${targetPkg}' does not match SHIM(${shimPkg}).`,
    });
  }
  const targetVer = semver.parse(rawVer);
  if (targetVer === null) {
    return createFinding({
      rule: "shim-missing-remove-when",
      path: parsed.relPath,
      line: 1,
      symbol: targetPkg,
      message: `Invalid semver target '${rawVer}' in Remove when clause.`,
    });
  }
  const locks = lockfile.secondary ? [lockfile, lockfile.secondary] : [lockfile];
  const results = locks.map((lock) =>
    resolveInstalledPackageVersion(lock, parsed.relPath, targetPkg),
  );
  const lookup =
    results.find(
      (result) =>
        result.status === "resolved" &&
        semver.satisfies(result.version, operator + targetVer.version, { includePrerelease: true }),
    ) ?? results.find((result) => result.status === "error");
  if (!lookup) return null;
  if (lookup.status === "error") {
    return createFinding({
      rule: "shim-unknown-package",
      path: parsed.relPath,
      line: 1,
      blocking: true,
      symbol: targetPkg,
      message: lookup.reason,
    });
  }
  return createFinding({
    rule: "shim-retirement-due",
    path: parsed.relPath,
    line: 1,
    blocking: true,
    symbol: targetPkg,
    message: `Shim for '${targetPkg}' is due for retirement: lockfile has ${lookup.version} (trigger ${operator} ${targetVer.version}).`,
  });
}

function evaluateReviewDate(
  parsed: ParsedSource,
  shimPkg: string,
  reviewDate: string,
  todayIso: string,
): readonly Finding[] {
  if (!isValidIsoDate(reviewDate)) {
    return [
      createFinding({
        rule: "shim-missing-remove-when",
        path: parsed.relPath,
        line: 1,
        blocking: true,
        symbol: shimPkg,
        message: `Invalid calendar date '${reviewDate}' in \`Remove when: review-by:\`.`,
      }),
    ];
  }
  if (todayIso > reviewDate) {
    return [
      createFinding({
        rule: "shim-retirement-due",
        path: parsed.relPath,
        line: 1,
        blocking: true,
        symbol: shimPkg,
        message: `Shim review-by deadline ${reviewDate} has expired (today is ${todayIso}).`,
      }),
    ];
  }
  const msDiff = Date.parse(`${reviewDate}T00:00:00Z`) - Date.parse(`${todayIso}T00:00:00Z`);
  const dayDiff = Math.round(msDiff / 86_400_000);
  if (dayDiff > MAX_REVIEW_HORIZON_DAYS) {
    return [
      createFinding({
        rule: "shim-missing-remove-when",
        path: parsed.relPath,
        line: 1,
        blocking: true,
        symbol: shimPkg,
        message: `Shim review-by deadline ${reviewDate} exceeds ${String(MAX_REVIEW_HORIZON_DAYS)}-day maximum horizon.`,
      }),
    ];
  }
  return [];
}

function evaluateRemoveWhen(
  parsed: ParsedSource,
  shimPkg: string,
  conditionRaw: string,
  lockfile: LockfileSnapshot,
  todayIso: string,
): readonly Finding[] {
  const cleanCond = conditionRaw.replace(/\*\/$/, "").trim();
  const dateMatch = REMOVE_DATE_RE.exec(cleanCond);
  if (dateMatch?.[1] !== undefined) {
    return evaluateReviewDate(parsed, shimPkg, dateMatch[1], todayIso);
  }
  const pkgMatch = REMOVE_PKG_RE.exec(cleanCond);
  if (pkgMatch?.[1] === undefined || pkgMatch[2] === undefined || pkgMatch[3] === undefined) {
    return [
      createFinding({
        rule: "shim-missing-remove-when",
        path: parsed.relPath,
        line: 1,
        symbol: shimPkg,
        message:
          "Invalid `Remove when:` syntax. Use `Remove when: <pkg> >= <semver>` (or `>`) or `Remove when: review-by: YYYY-MM-DD`.",
      }),
    ];
  }
  const err = evaluatePackageRemoveWhen({
    parsed,
    shimPkg,
    targetPkg: pkgMatch[1],
    operator: pkgMatch[2],
    rawVer: pkgMatch[3],
    lockfile,
  });
  return err !== null ? [err] : [];
}

function validateShimModule(
  parsed: ParsedSource,
  lockfile: LockfileSnapshot,
  todayIso: string,
): readonly Finding[] {
  const jsdoc = extractLeadingJsDoc(parsed);
  if (jsdoc === null) {
    return [
      createFinding({
        rule: "shim-missing-tag",
        path: parsed.relPath,
        line: 1,
        message:
          "Shim module requires a leading JSDoc with `SHIM(<pkg>): <reason>` and `Remove when:`.",
      }),
    ];
  }
  const tagMatch = SHIM_TAG_RE.exec(jsdoc);
  if (tagMatch?.[1] === undefined || tagMatch[2] === undefined) {
    return [
      createFinding({
        rule: "shim-missing-tag",
        path: parsed.relPath,
        line: 1,
        message: "Leading JSDoc must include `SHIM(<package>): <concrete reason>` on one line.",
      }),
    ];
  }
  const findings: Finding[] = [];
  const shimPkg = tagMatch[1].trim();
  const reason = tagMatch[2].trim();
  if (reason.length < 10 || PLACEHOLDER_RE.test(reason)) {
    findings.push(
      createFinding({
        rule: "shim-invalid-reason",
        path: parsed.relPath,
        line: 1,
        symbol: shimPkg,
        message: `Shim reason '${reason}' is too vague; explain the concrete upstream limitation.`,
      }),
    );
  }
  const removeMatch = REMOVE_WHEN_RE.exec(jsdoc);
  if (removeMatch?.[1] === undefined) {
    findings.push(
      createFinding({
        rule: "shim-missing-remove-when",
        path: parsed.relPath,
        line: 1,
        symbol: shimPkg,
        message:
          "Shim JSDoc missing `Remove when: <pkg> >= <semver>` or `Remove when: review-by: YYYY-MM-DD`.",
      }),
    );
    return findings;
  }
  findings.push(...evaluateRemoveWhen(parsed, shimPkg, removeMatch[1], lockfile, todayIso));
  return findings;
}

/**
 * Validate shim quarantine placement, barrel index purity, metadata tags, lockfile triggers, and budget.
 */
export function checkShims(
  parsedFiles: readonly ParsedSource[],
  config: SlopGuardConfig,
  lockfile: LockfileSnapshot,
  todayIso: string,
): readonly Finding[] {
  const findings: Finding[] = [];
  let shimModuleCount = 0;

  for (const parsed of parsedFiles) {
    const inCanonicalShim = isUnderAny(parsed.relPath, config.shimPaths);
    if (!inCanonicalShim) {
      const hasShimDir = parsed.relPath.split("/").includes("_shims");
      const hasShimComment = parsed.comments.some((comment) => SHIM_TAG_RE.test(comment.value));
      if (hasShimDir || hasShimComment) {
        findings.push(
          createFinding({
            rule: "shims-must-be-quarantined",
            path: parsed.relPath,
            line: 1,
            message: "Shim module or `SHIM(...)` marker found outside configured `shim_paths`.",
          }),
        );
      }
      continue;
    }

    if (/^index\.[cm]?ts$/i.test(path.posix.basename(parsed.relPath))) {
      findings.push(...checkShimBarrelIndex(parsed, config));
      continue;
    }
    shimModuleCount += 1;
    findings.push(...validateShimModule(parsed, lockfile, todayIso));
  }

  if (shimModuleCount > config.maxShimFiles) {
    findings.push(
      createFinding({
        rule: "shim-budget-exceeded",
        path: config.shimPaths[0] ?? "src/_shims",
        line: 1,
        symbol: "shim_budget",
        metricValue: shimModuleCount,
        message: `Found ${String(shimModuleCount)} shim modules (limit ${String(config.maxShimFiles)}).`,
      }),
    );
  }
  return findings;
}
