import assert from "node:assert/strict";
import path from "node:path";
import { z } from "zod";
import {
  FulfillmentClientError,
  HttpFulfillmentClient,
} from "../../src/clients/fulfillment-client.ts";
import { SqliteOrderRepository } from "../../src/db/sqlite-order-repo.ts";
import { InvalidOrderTransitionError, type OrderRecord } from "../../src/domain/order.ts";
import { OrderService } from "../../src/services/order-service.ts";
import { start, type Edge } from "./order-model.ts";

export type Command = { actor: string; outcome: "cancel" | "success" | "lost" | "failed" };
type Defect = "duplicate-effect" | "missing-rollback";
type Action = Edge[1];
const migrations = path.resolve(import.meta.dirname, "../../migrations");

class Mismatch extends Error {
  readonly action: Action;
  constructor(action: Action, detail: string) {
    super(detail);
    this.action = action;
  }
}

class NoRollback extends SqliteOrderRepository {
  override compareAndSwapStatus(
    params: Parameters<SqliteOrderRepository["compareAndSwapStatus"]>[0],
  ) {
    return params.nextStatus === "created" ? null : super.compareAndSwapStatus(params);
  }
}

class Trace {
  readonly repo: SqliteOrderRepository;
  readonly events: Edge[] = [];
  readonly processed = new Set<string>();
  readonly duplicate: boolean;
  attempts = 0;
  effects = 0;
  previous = start;
  constructor(defect?: Defect) {
    const Repository = defect === "missing-rollback" ? NoRollback : SqliteOrderRepository;
    this.repo = new Repository(":memory:", migrations);
    this.duplicate = defect === "duplicate-effect";
  }

  observe(owner: string, phase: string) {
    const row = this.repo.findById("order-1");
    if (!row || row.totalCents !== 500) throw new Error("Order lost or repriced");
    if ((row.status === "confirmed") !== (row.fulfillmentRef === "receipt"))
      throw new Error("Unexpected fulfillment reference");
    return [row.status, row.version, owner, this.attempts, this.effects, phase].join(":");
  }

  record(action: Action, owner: string, phase = "idle") {
    const state = this.observe(owner, phase);
    this.events.push([this.previous, action, state]);
    this.previous = state;
  }

  service({ actor, outcome }: Command) {
    const fulfillment = new HttpFulfillmentClient({
      baseUrl: "https://fulfillment.invalid",
      timeoutMs: 1000,
      fetchImpl: async (_url, init) => {
        this.record("ReserveConfirm", actor, "reserved");
        this.attempts += 1;
        this.record("Send", actor, "sent");
        const { orderId } = z
          .object({
            orderId: z.literal("order-1"),
            itemSku: z.literal("TEST"),
            quantity: z.literal(1),
          })
          .parse(JSON.parse(z.string().parse(init?.body)));
        assert.equal(init?.method, "POST");
        if (outcome === "failed") return new Response(null, { status: 503 });
        if (this.duplicate || !this.processed.has(orderId)) this.effects += 1;
        this.processed.add(orderId);
        this.record("Accept", actor, "accepted");
        if (outcome === "lost") throw new Error("Accepted but response lost");
        return Response.json({ referenceId: "receipt" });
      },
    });
    return new OrderService({
      repo: this.repo,
      fulfillment,
      ids: { nextId: () => "order-1" },
      clock: { nowIso: () => "2026-01-01T00:00:00Z" },
    });
  }

  async confirm(command: Command, service: OrderService) {
    if (!this.previous.startsWith("created:")) return service.confirmOrder("order-1");
    const rival = this.service({
      actor: command.actor === "actor1" ? "actor2" : "actor1",
      outcome: "success",
    });
    const pending = service.confirmOrder("order-1");
    const compete = async () => {
      const reserved = this.repo.findById("order-1");
      assert.equal(reserved?.status, "confirming");
      assert.throws(() => rival.cancelOrder("order-1"), InvalidOrderTransitionError);
      const rejected = rival.confirmOrder("order-1");
      assert.deepEqual(this.repo.findById("order-1"), reserved);
      await assert.rejects(rejected, InvalidOrderTransitionError);
    };
    const [result, contention] = await Promise.allSettled([pending, compete()]);
    if (contention.status === "rejected") throw contention.reason;
    if (result.status === "rejected") throw result.reason;
    return result.value;
  }

  async execute(command: Command, graph: Edge[]) {
    const { actor, outcome } = command;
    const service = this.service(command);
    const before = this.previous;
    let result: OrderRecord;
    try {
      result =
        outcome === "cancel"
          ? service.cancelOrder("order-1")
          : await this.confirm(command, service);
    } catch (err: unknown) {
      if (err instanceof InvalidOrderTransitionError) {
        const enabled = graph.some(
          ([source, action]) =>
            source === before && action === (outcome === "cancel" ? "Cancel" : "ReserveConfirm"),
        );
        if (
          enabled ||
          before !== this.previous ||
          before !== this.observe(before.split(":")[2] ?? "", "idle")
        )
          throw err;
        return;
      }
      if (!(err instanceof FulfillmentClientError) || (outcome !== "lost" && outcome !== "failed"))
        throw err;
      if (outcome === "lost" && this.events.at(-1)?.[1] !== "Accept") throw err;
      if (outcome === "failed" && err.statusCode !== 503) throw err;
      this.record("Rollback", "none");
      return;
    }
    if (
      result.version !== this.repo.findById("order-1")?.version ||
      result.status !== (outcome === "cancel" ? "cancelled" : "confirmed")
    )
      throw new Error("Invalid result");
    this.record(outcome === "cancel" ? "Cancel" : "FinalizeConfirm", actor);
  }
}

export async function trace(graph: Edge[], commands: Command[], defect?: Defect) {
  const run = new Trace(defect);
  try {
    run.service({ actor: "actor1", outcome: "success" }).createOrder({
      customerEmail: "test@example.org",
      itemSku: "TEST",
      quantity: 1,
      unitPriceCents: 500,
    });
    if (run.observe("none", "idle") !== start) throw new Error("Wrong initial state");
    await commands.reduce(
      (previous, command) => previous.then(() => run.execute(command, graph)),
      Promise.resolve(),
    );
    const ids = run.events.map((edge) => edge.join(","));
    const allowed = new Set(graph.map((edge) => edge.join(",")));
    for (const edge of run.events) {
      if (!allowed.has(edge.join(",")))
        throw new Mismatch(
          edge[1],
          "Unexpected step " + edge.join(",") + " in " + JSON.stringify(commands),
        );
    }
    return ids;
  } finally {
    run.repo.close();
  }
}

export async function controls(graph: Edge[]) {
  const retry: Command[] = [
    { actor: "actor1", outcome: "lost" },
    { actor: "actor2", outcome: "success" },
  ];
  await trace(graph, retry);
  const detect = async (defect: Defect) => {
    try {
      await trace(graph, defect === "missing-rollback" ? retry.slice(0, 1) : retry, defect);
    } catch (err: unknown) {
      if (
        !(err instanceof Mismatch) ||
        err.action !== (defect === "duplicate-effect" ? "Accept" : "Rollback")
      )
        throw err;
      return defect;
    }
    throw new Error("Surviving negative fixture " + defect);
  };
  return Promise.all([detect("duplicate-effect"), detect("missing-rollback")]);
}
