import { execFileSync, spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { z } from "zod";

const verification = path.resolve(import.meta.dirname, "../../verification");
const snapshot = path.join(verification, "OrderState.json");
const jar = "tla2tools-1.7.4.jar";
const sha = "936a262061c914694dfd669a543be24573c45d5aa0ff20a8b96b23d01e050e88";

export function digest(text: string | Buffer) {
  return createHash("sha256").update(text).digest("hex");
}

async function prepareJar(tmp: string) {
  for (const directory of ["slop-guard-tla", "ara-tla"]) {
    const cached = path.join(
      process.env["XDG_CACHE_HOME"] ?? path.join(os.homedir(), ".cache"),
      directory,
      jar,
    );
    if (fs.existsSync(cached) && digest(fs.readFileSync(cached)) === sha) return cached;
  }
  const response = await fetch(
    "https://github.com/tlaplus/tlaplus/releases/download/v1.7.4/tla2tools.jar",
    { signal: AbortSignal.timeout(60000) },
  );
  const bytes = Buffer.from(await response.arrayBuffer());
  if (!response.ok || digest(bytes) !== sha)
    throw new Error("TLC download or SHA-256 verification failed");
  const file = path.join(tmp, jar);
  fs.writeFileSync(file, bytes);
  return file;
}

export const start = "created:1:none:0:0:idle";
const Edge = z.tuple([
  z.string(),
  z.enum(["ReserveConfirm", "Send", "Accept", "Rollback", "FinalizeConfirm", "Cancel"]),
  z.string(),
]);
export type Edge = z.infer<typeof Edge>;

function state(label: string) {
  const fields = new Map(
    label.split("\n").map((row) => {
      const [key, value] = row.slice(3).split(" = ");
      return [key, value?.replaceAll('"', "")];
    }),
  );
  return ["status", "version", "owner", "attempts", "effects", "phase"]
    .map((k) => {
      const value = fields.get(k);
      if (!value) throw new Error("Missing TLC field: " + k);
      return value;
    })
    .join(":");
}

function fromDot(dot: string): Edge[] {
  const nodes = new Map<string, string>();
  const edges: [string, string, string][] = [];
  const initial: string[] = [];
  for (const row of dot.split("\n")) {
    if (!/^-?\d/.test(row)) continue;
    const parsed = /^(-?\d+) (?:-> (-?\d+) )?\[label=("(?:[^"\\]|\\.)*")/.exec(row);
    if (!parsed?.[1] || !parsed[3]) throw new Error("Malformed TLC row: " + row);
    const label = z.string().parse(JSON.parse(parsed[3]));
    if (parsed[2]) edges.push([parsed[1], label, parsed[2]]);
    else {
      const key = state(label);
      if (row.includes("style = filled")) initial.push(key);
      if (nodes.has(parsed[1])) throw new Error("Duplicate TLC node");
      nodes.set(parsed[1], key);
    }
  }
  if (initial.length !== 1 || initial[0] !== start || nodes.size !== new Set(nodes.values()).size)
    throw new Error("Invalid TLC state projection");
  return edges
    .map(([a, action, b]) => Edge.parse([nodes.get(a), action, nodes.get(b)]))
    .toSorted((a, b) => (a.join(",") < b.join(",") ? -1 : 1));
}

async function generate() {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "orders-tlc-"));
  try {
    for (const name of ["OrderState.cfg", "OrderState.tla"])
      fs.copyFileSync(path.join(verification, name), path.join(tmp, name));
    const args = [
      "-Xmx512m",
      "-XX:+UseParallelGC",
      "-Djava.io.tmpdir=" + tmp,
      "-jar",
      await prepareJar(tmp),
      "-workers",
      "1",
      "-fp",
      "0",
      "-seed",
      "0",
      "-deadlock",
      "-dump",
      "dot,actionlabels",
      "orders.dot",
      "-config",
      "OrderState.cfg",
      "OrderState.tla",
    ];
    const [cmd, options] =
      spawnSync("java", ["-version"]).status === 0
        ? (["java", args] as const)
        : (["mise", ["exec", "java@temurin-21.0.8+9", "--", "java", ...args]] as const);
    execFileSync(cmd, options, { cwd: tmp, stdio: ["ignore", process.stderr, "inherit"] });
    return fromDot(fs.readFileSync(path.join(tmp, "orders.dot"), "utf8"));
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
}

export async function loadGraph(formal: boolean, write: boolean) {
  if (formal || write) {
    const graph = await generate();
    if (!graph.length) throw new Error("Empty TLC graph");
    const text = "[\n" + graph.map((edge) => JSON.stringify(edge)).join(",\n") + "\n]\n";
    if (write) {
      fs.writeFileSync(snapshot, text);
      console.log("Transition digest", digest(graph.map((edge) => edge.join(",") + "\n").join("")));
    } else if (fs.readFileSync(snapshot, "utf8") !== text)
      throw new Error("TLC graph drifted. Review and regenerate with --export-graph.");
  }
  return z
    .array(Edge)
    .nonempty()
    .parse(JSON.parse(fs.readFileSync(snapshot, "utf8")));
}
