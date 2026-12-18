"""Generate requests independently of the graph, including invalid transitions and races."""

import asyncio

from hypothesis import Phase, given, settings
from hypothesis import strategies as st

from refsvc.db import SqlAlchemyOrderRepository
from refsvc.domain import OrderStatus
from verification.conformance.graph import Graph
from verification.conformance.replay import trace


def explore(
    loop: asyncio.Runner, repo: SqlAlchemyOrderRepository, graph: Graph, *, deep: bool
) -> list[str]:
    starts = [i for i, node in enumerate(graph) if node.initial]
    requests = [f"{actor}.{target}" for actor in range(2) for target in OrderStatus]
    sequences = set()

    @settings(
        max_examples=200 if deep else 50,
        derandomize=True,
        deadline=None,
        phases=(Phase.generate, Phase.shrink),
    )
    @given(st.sampled_from(starts), st.lists(st.sampled_from(requests), min_size=3, max_size=12))
    def check(start: int, commands: list[str]) -> None:
        sequences.add(loop.run(trace(repo, graph, start, commands)))

    check()
    return sorted(sequences)
