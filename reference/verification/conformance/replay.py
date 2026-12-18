"""Match scheduled SQL outcomes to graph edges in both directions."""

from collections.abc import Iterable
from typing import NamedTuple

from refsvc.db import SqlAlchemyOrderRepository
from refsvc.domain import OrderStatus
from refsvc.services import OrderService
from verification.conformance.adapter import Actors, MismatchError, scenario
from verification.conformance.graph import Graph, identity, paths


class Step(NamedTuple):
    command: str
    action: str
    destination: int


async def step(actors: Actors, graph: Graph, source: int, request: str) -> Step:
    actor, verb = request.split(".")
    if actor in actors.pending:
        command = f"{actor}.commit"
        action = await actors.commit(actor)
    else:
        command = request
        action = await actors.start(actor, OrderStatus(verb))
    order = await actors.read()
    move = graph[source].moves.get(command)
    if move is None or action != move.action or order != graph[move.destination].order:
        msg = f"State {source}, {command}: observed {action} {order}, expected {move}"
        raise MismatchError(msg)
    return Step(command, action, move.destination)


async def trace(
    repo: SqlAlchemyOrderRepository,
    graph: Graph,
    start: int,
    commands: Iterable[str],
    service: type[OrderService] = OrderService,
) -> str:
    source = start
    history = [str(start)]
    async with scenario(repo, graph[start].order, service) as actors:
        for command in commands:
            try:
                result = await step(actors, graph, source, command)
            except MismatchError as exc:
                msg = f"{','.join(history)} -> {command}: {exc}"
                raise MismatchError(msg) from exc
            history.append(result.command)
            source = result.destination
    return ",".join(history)


async def replay(repo: SqlAlchemyOrderRepository, graph: Graph) -> list[str]:
    """Reach each state through real calls and exercise each distinct outgoing command."""
    exercised = []
    for source, (start, prefix) in paths(graph).items():
        for command, move in graph[source].moves.items():
            route = (*prefix, command)
            actual = await trace(repo, graph, start, route)
            if actual != ",".join((str(start), *route)):
                msg = f"Requested {route}, exercised {actual}"
                raise MismatchError(msg)
            exercised.append(identity(source, command, move))
    return sorted(exercised)
