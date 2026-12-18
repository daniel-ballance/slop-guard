/**
 * Primitive TOML field, waiver, layer-rule, and date validators for `config.ts`.
 */

import { parse as parseToml } from "smol-toml";
import type { AuthoritativeLockfile, LayerRule, Waiver } from "./config-defaults.ts";
import { isRecord } from "./syntax.ts";
import { policyPath, type PolicyTree } from "./config-paths.ts";

/**
 * Check whether an ISO YYYY-MM-DD string represents a real calendar date.
 */
export function isValidIsoDate(raw: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(raw)) {
    return false;
  }
  const [yStr, mStr, dStr] = raw.split("-");
  const year = Number.parseInt(yStr ?? "", 10);
  const month = Number.parseInt(mStr ?? "", 10);
  const day = Number.parseInt(dStr ?? "", 10);
  if (month < 1 || month > 12 || day < 1 || day > 31) {
    return false;
  }
  const probe = new Date(Date.UTC(year, month - 1, day));
  return (
    probe.getUTCFullYear() === year &&
    probe.getUTCMonth() === month - 1 &&
    probe.getUTCDate() === day
  );
}

/**
 * Parse a normalized relative-path string array from TOML config.
 */
export function asStrArray(
  raw: unknown,
  fallback: readonly string[],
  field: string,
  tree?: PolicyTree,
): readonly string[] {
  if (raw === undefined || raw === null) {
    return fallback;
  }
  if (!Array.isArray(raw) || !raw.every((item) => typeof item === "string")) {
    throw new Error(`[ts].${field} must be an array of strings`);
  }
  return raw.map((item) => policyPath(item, field, tree));
}

/**
 * Parse a trimmed raw string array from TOML config.
 */
export function asRawStrArray(
  raw: unknown,
  fallback: readonly string[],
  field: string,
): readonly string[] {
  if (raw === undefined || raw === null) {
    return fallback;
  }
  if (!Array.isArray(raw) || !raw.every((item) => typeof item === "string")) {
    throw new Error(`[ts].${field} must be an array of strings`);
  }
  return raw.map((item) => item.trim()).filter((item) => item.length > 0);
}

/**
 * Parse a positive integer option from TOML config.
 */
export function asPosInt(raw: unknown, fallback: number, field: string): number {
  if (raw === undefined || raw === null) {
    return fallback;
  }
  if (typeof raw !== "number" || !Number.isInteger(raw) || raw < 1) {
    throw new Error(`[ts].${field} must be a positive integer`);
  }
  return raw;
}

/**
 * Parse a boolean option from TOML config.
 */
export function asBool(raw: unknown, fallback: boolean, field: string): boolean {
  if (raw === undefined || raw === null) {
    return fallback;
  }
  if (typeof raw !== "boolean") {
    throw new Error(`[ts].${field} must be a boolean`);
  }
  return raw;
}

/**
 * Parse optional `[ts].authoritative_lockfile` strictly as `pnpm-lock.yaml` or `package-lock.json`.
 */
export function parseAuthoritativeLockfile(raw: unknown): AuthoritativeLockfile | null {
  if (raw === undefined || raw === null) {
    return null;
  }
  if (typeof raw !== "string") {
    throw new Error("[ts].authoritative_lockfile must be 'pnpm-lock.yaml' or 'package-lock.json'.");
  }
  const clean = policyPath(raw, "authoritative_lockfile");
  if (clean === "pnpm-lock.yaml" || clean === "package-lock.json") {
    return clean;
  }
  throw new Error(
    `Invalid [ts].authoritative_lockfile '${raw}'; expected 'pnpm-lock.yaml' or 'package-lock.json'.`,
  );
}

/**
 * Parse `[[ts.layer_rules]]` entries from TOML config.
 */
export function parseLayerRules(raw: unknown): readonly LayerRule[] {
  if (raw === undefined || raw === null) {
    return [];
  }
  if (!Array.isArray(raw)) {
    throw new Error("[ts].layer_rules must be an array of tables");
  }
  return raw.map((item) => {
    if (!isRecord(item)) {
      throw new Error("Each layer_rules entry must be a TOML table");
    }
    const name = typeof item["name"] === "string" ? item["name"].trim() : "";
    const from = asStrArray(item["from"], [], "layer_rules.from");
    const forbid = asRawStrArray(item["forbid"], [], "layer_rules.forbid");
    if (name.length === 0 || from.length === 0 || forbid.length === 0) {
      throw new Error("Each layer_rules entry requires non-empty name, from, and forbid");
    }
    return { name, from, forbid };
  });
}

function parseSingleWaiver(entry: unknown): Waiver {
  if (!isRecord(entry)) {
    throw new Error("Each [[waiver]] entry must be a TOML table");
  }
  const rule = typeof entry["rule"] === "string" ? entry["rule"].trim() : "";
  const relPath = typeof entry["path"] === "string" ? policyPath(entry["path"], "waiver.path") : "";
  const reason = typeof entry["reason"] === "string" ? entry["reason"].trim() : "";
  const rawExpires = entry["expires"];
  const expires =
    rawExpires instanceof Date
      ? rawExpires.toISOString().slice(0, 10)
      : typeof rawExpires === "string"
        ? rawExpires.trim()
        : "";
  if (!rule || !relPath || !reason || !isValidIsoDate(expires)) {
    throw new Error(
      `Waiver entry missing valid rule/path/reason/expires: ${JSON.stringify(entry)}`,
    );
  }
  return { rule, path: relPath, reason, expires };
}

/**
 * Parse optional `waivers.toml` into validated Waiver records.
 */
export function parseWaivers(rawToml: string | null | undefined): readonly Waiver[] {
  if (rawToml === null || rawToml === undefined) {
    return [];
  }
  const parsed = parseToml(rawToml);
  const rawList = isRecord(parsed) ? parsed["waiver"] : undefined;
  if (rawList === undefined) {
    return [];
  }
  if (!Array.isArray(rawList)) {
    throw new Error("waivers.toml `waiver` must be an array of tables ([[waiver]])");
  }
  return rawList.map((entry) => parseSingleWaiver(entry));
}
