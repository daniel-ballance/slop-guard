"""Project TLC's labelled order graph onto actor commands and persisted order fields."""

import hashlib
import json
import re
from collections import Counter, deque
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from refsvc.domain import OrderStatus

SNAPSHOT = Path(__file__).with_name("orders.json")
REJECT = "ReadAndRejectInvalid"
type OrderView = tuple[OrderStatus, int, int]


class Move(NamedTuple):
    action: str
    destination: int


@dataclass
class Node:
    initial: bool
    order: OrderView
    moves: dict[str, Move]


type Graph = list[Node]


def load_graph() -> Graph:
    rows = json.loads(SNAPSHOT.read_bytes())
    return [
        Node(
            initial,
            (OrderStatus(status), version, total),
            {command: Move(*move) for command, move in moves.items()},
        )
        for initial, (status, version, total), moves in rows
    ]


def paths(graph: Graph) -> dict[int, tuple[int, tuple[str, ...]]]:
    """Return one shortest prefix to each node, including its starting node."""
    routes: dict[int, tuple[int, tuple[str, ...]]] = {
        i: (i, ()) for i, node in enumerate(graph) if node.initial
    }
    pending = deque(routes)
    while pending:
        source = pending.popleft()
        start, prefix = routes[source]
        for command, move in graph[source].moves.items():
            if move.destination not in routes:
                routes[move.destination] = (start, (*prefix, command))
                pending.append(move.destination)
    if not routes or len(routes) != len(graph):
        msg = "Empty or disconnected TLC graph"
        raise ValueError(msg)
    return routes


def identity(source: int, command: str, move: Move) -> str:
    return f"{source}:{command}:{move.action}:{move.destination}"


def inventory(graph: Graph) -> list[str]:
    return sorted(
        identity(i, command, move)
        for i, node in enumerate(graph)
        for command, move in node.moves.items()
    )


def inventory_digest(items: list[str]) -> str:
    return hashlib.sha256("".join(f"{item}\n" for item in sorted(items)).encode()).hexdigest()


def _parse_dot(dot: str):
    states = {}
    edges = []
    initial = set()
    for line in dot.splitlines():
        if not re.match(r"^-?\d", line):
            continue
        found = re.match(r'^(-?\d+) (?:-> (-?\d+) )?\[label=("(?:[^"\\]|\\.)*")', line)
        if found is None:
            msg = f"Unrecognised TLC graph row: {line}"
            raise ValueError(msg)
        source, target, raw = found.groups()
        label = json.loads(raw)
        if target is not None:
            edges.append((source, target, label))
            continue
        if "style = filled" in line:
            initial.add(source)
        fields = {}
        for row in label.splitlines():
            key, value = row.removeprefix("/\\ ").split(" = ")
            fields[key] = json.loads(
                value.replace("<<", "[")
                .replace(">>", "]")
                .replace("TRUE", "true")
                .replace("FALSE", "false")
            )
        if source in states:
            msg = "Duplicate TLC node"
            raise ValueError(msg)
        states[source] = fields
    return states, edges, initial


def _complete_rejections(node: Node, phases: list[str], index: int, count: int) -> None:
    """Recover omitted rejection arguments from idle actors and check multiplicity."""
    for actor, phase in enumerate(phases):
        if phase == "idle":
            for target in OrderStatus:
                command = f"{actor}.{target}"
                if command not in node.moves:
                    node.moves[command] = Move(REJECT, index)
                    count -= 1
    if count != 0:
        msg = f"Invalid TLC rejection multiplicity at state {index}"
        raise ValueError(msg)


def export_graph(dot: str) -> Graph:
    states, edges, initial = _parse_dot(dot)
    indices = {key: i for i, key in enumerate(sorted(states))}
    graph = [
        Node(key in initial, (OrderStatus(s["status"]), s["version"], s["total_cents"]), {})
        for key in indices
        for s in [states[key]]
    ]
    rejects = Counter()
    for source, target, action in edges:
        if source == target and action == REJECT:
            rejects[source] += 1
            continue
        src, dst = states[source], states[target]
        (actor,) = [i for i in range(2) if src["actor_phase"][i] != dst["actor_phase"][i]]
        verb = dst["actor_target"][actor] if action == "ReadAndValidate" else "commit"
        command = f"{actor}.{verb}"
        moves = graph[indices[source]].moves
        if moves.get(command) == Move(action, indices[target]):
            continue
        if command in moves or action not in {"ReadAndValidate", "CasCommit", "CasConflict"}:
            msg = f"Duplicate or unknown TLC action: {command} {action}"
            raise ValueError(msg)
        moves[command] = Move(action, indices[target])
    for key, index in indices.items():
        _complete_rejections(graph[index], states[key]["actor_phase"], index, rejects[key])
    paths(graph)
    return graph


def reconcile(dot: str, *, write: bool) -> None:
    graph = export_graph(dot)
    items = inventory(graph)
    digest = inventory_digest(items)
    print(f"TLC order graph: {len(graph)} states, {len(items)} moves, SHA-256 {digest}")
    if write:
        rows = [json.dumps([n.initial, n.order, n.moves], sort_keys=True) for n in graph]
        SNAPSHOT.write_text("[\n" + ",\n".join(rows) + "\n]\n", encoding="utf-8")
    elif graph != load_graph():
        msg = "TLC graph drifted. Review and regenerate with --export-graph."
        raise ValueError(msg)
