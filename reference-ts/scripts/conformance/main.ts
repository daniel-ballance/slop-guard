import fs from "node:fs";
import path from "node:path";
import { z } from "zod";
import { digest, loadGraph, start, type Edge } from "./order-model.ts";
import { type Command, controls, trace } from "./order-traces.ts";

const root = path.resolve(import.meta.dirname, "../..");
const manifestPath = path.join(root, "verification/manifest.json");
const Area = z.looseObject({
  name: z.string(),
  covered_sha256: z.record(z.string(), z.string()),
  conformance: z.strictObject({
    transitions_sha256: z.string(),
    negative_fixtures: z.array(z.string()),
    min_sequences: z.number().int().positive(),
  }),
});

const Manifest = z.strictObject({ version: z.literal(1), areas: z.tuple([Area]) });

function updateHashes() {
  const manifest = Manifest.parse(JSON.parse(fs.readFileSync(manifestPath, "utf8")));
  const files = manifest.areas[0].covered_sha256;
  for (const name of Object.keys(files))
    files[name] = digest(fs.readFileSync(path.join(root, name)));
  fs.writeFileSync(manifestPath, JSON.stringify(manifest, null, 2) + "\n");
}

function routes(graph: Edge[], state = start, prefix: Edge[] = []): Edge[][] {
  const outgoing = graph.filter(([from]) => from === state);
  if (outgoing.length === 0) return [prefix];
  if (prefix.length >= graph.length) throw new Error("Unbounded order graph");
  return outgoing.flatMap((edge) => routes(graph, edge[2], [...prefix, edge]));
}

function commands(route: Edge[]) {
  const result: Command[] = [];
  for (const [from, action, to] of route) {
    const actor = (action === "Cancel" ? to : from).split(":")[2];
    if (!actor) throw new Error("Missing actor");
    if (action === "Cancel") result.push({ actor, outcome: "cancel" });
    if (action === "FinalizeConfirm") result.push({ actor, outcome: "success" });
    if (action === "Rollback")
      result.push({ actor, outcome: from.endsWith(":accepted") ? "lost" : "failed" });
  }
  return result;
}

async function replay(graph: Edge[]) {
  const covered = await Promise.all(
    routes(graph).map(async (route) => {
      const actual = await trace(graph, commands(route));
      const wanted = route.map((edge) => edge.join(","));
      if (actual.join("\n") !== wanted.join("\n"))
        throw new Error("Replay diverged: " + JSON.stringify({ actual, wanted }));
      return actual;
    }),
  );
  return [...new Set(covered.flat())].toSorted();
}

async function explore(graph: Edge[]) {
  const outcomes: Command["outcome"][] = ["success", "cancel", "failed", "lost"];
  const inputs = ["actor1", "actor2"].flatMap((actor) =>
    outcomes.map((outcome) => ({ actor, outcome })),
  );
  const cases = inputs.flatMap((first) =>
    [[first]].concat(inputs.map((second) => [first, second])),
  );
  return Promise.all(
    cases.map(async (sequence) => {
      await trace(graph, sequence);
      return sequence.map((item) => item.actor + "." + item.outcome).join(",");
    }),
  );
}

function verifiedInputs() {
  const raw = fs.readFileSync(manifestPath);
  const {
    areas: [area],
  } = Manifest.parse(JSON.parse(raw.toString()));
  const files: Record<string, string> = {};
  for (const [name, hash] of Object.entries(area.covered_sha256)) {
    files[name] = digest(fs.readFileSync(path.join(root, name)));
    if (files[name] !== hash) throw new Error("Manifest SHA-256 drift on " + name);
  }
  return { raw, area, files };
}

async function generate(file: string, formal: boolean) {
  const { raw, area, files } = verifiedInputs();
  const graph = await loadGraph(formal, false);
  const expected = graph.map((edge) => edge.join(",")).toSorted();
  if (digest(expected.join("\n") + "\n") !== area.conformance.transitions_sha256)
    throw new Error("Transition inventory drifted");
  const evidence = {
    name: area.name,
    covered_sha256: files,
    expected,
    exercised: new Array<string>(),
    sequences: new Array<string>(),
    detected: new Array<string>(),
    counterexamples: new Array<string>(),
  };
  try {
    evidence.exercised = await replay(graph);
    evidence.sequences = await explore(graph);
    evidence.detected = await controls(graph);
    if (
      evidence.exercised.join("\n") !== expected.join("\n") ||
      evidence.sequences.length < area.conformance.min_sequences ||
      evidence.detected.toSorted().join("\n") !==
        area.conformance.negative_fixtures.toSorted().join("\n")
    )
      throw new Error("Incomplete replay, exploration or negative fixtures");
    console.log(
      "Matched",
      expected.length,
      "moves,",
      evidence.sequences.length,
      "sequences, caught",
      evidence.detected,
    );
  } catch (err: unknown) {
    evidence.counterexamples.push(String(err));
    throw err;
  } finally {
    fs.writeFileSync(
      file,
      JSON.stringify({ version: 1, manifest_sha256: digest(raw), areas: [evidence] }, null, 2) +
        "\n",
    );
  }
}

if (process.argv[2] === "--export-graph") await loadGraph(true, true);
else if (process.argv[2] === "--check-inputs") verifiedInputs();
else if (process.argv[2] === "--update") updateHashes();
else if (process.argv[2] === "--report" && process.argv[3])
  await generate(process.argv[3], process.argv.includes("--formal"));
else throw new Error("Expected --export-graph, --update or --report <path> [--formal]");
