"""Produce fresh conformance evidence for the reference order service."""

import argparse
import asyncio
import json
import tempfile
from pathlib import Path

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from refsvc.db import Base, SqlAlchemyOrderRepository
from verification.check_sync import MANIFEST_PATH, ROOT, check_sync, sha256_file
from verification.conformance.explore import explore
from verification.conformance.graph import inventory, inventory_digest, load_graph, reconcile
from verification.conformance.negative import controls
from verification.conformance.replay import replay
from verification.run_tla import run_all_tla_specs


def validate(policy, evidence) -> None:
    if (
        inventory_digest(evidence["expected"]) != policy["transitions_sha256"]
        or evidence["exercised"] != evidence["expected"]
        or len(evidence["sequences"]) < policy["min_sequences"]
        or sorted(evidence["detected"]) != sorted(policy["negative_fixtures"])
    ):
        msg = "Incomplete replay, exploration or negative fixtures"
        raise ValueError(msg)


def run(report: Path, *, deep: bool) -> None:
    if not check_sync()[0]:
        msg = "Conformance manifest drifted"
        raise ValueError(msg)
    (area,) = json.loads(MANIFEST_PATH.read_bytes())["areas"]
    graph = load_graph()
    evidence = {
        "name": area["name"],
        "covered_sha256": {p: sha256_file(ROOT / p) for p in area["covered_sha256"]},
        "expected": inventory(graph),
        "exercised": [],
        "sequences": [],
        "detected": [],
        "counterexamples": [],
    }
    data = {"version": 1, "manifest_sha256": sha256_file(MANIFEST_PATH), "areas": [evidence]}
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    async def prepare() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    with asyncio.Runner() as loop:
        try:
            loop.run(prepare())
            factory = async_sessionmaker(engine, expire_on_commit=False)
            repo = SqlAlchemyOrderRepository(factory)
            evidence["exercised"] = loop.run(replay(repo, graph))
            evidence["sequences"] = explore(loop, repo, graph, deep=deep)
            evidence["detected"] = loop.run(controls(factory, graph))
            validate(area["conformance"], evidence)
            print(
                f"Matched {len(evidence['exercised'])} moves, "
                f"{len(evidence['sequences'])} sequences, caught {evidence['detected']}"
            )
        except Exception as exc:
            evidence["counterexamples"] = [str(exc)]
            raise
        finally:
            loop.run(engine.dispose())
            report.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--report", type=Path)
    mode.add_argument("--export-graph", action="store_true")
    parser.add_argument("--formal", action="store_true")
    args = parser.parse_args()
    if args.export_graph or args.formal:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "graph.dot"
            run_all_tla_specs(graph_path=path)
            reconcile(path.read_text(encoding="utf-8"), write=args.export_graph)
    if args.report:
        run(args.report, deep=args.formal)


if __name__ == "__main__":
    main()
