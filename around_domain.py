"""Directed impact of visible assertions. A shared work reference is a bridge, never an item."""
from dataclasses import dataclass
from typing import Callable, Iterable


class TooBroad(Exception):
    """No complete result can be delivered within the local limits."""


@dataclass(frozen=True)
class Query:
    subject: str
    depth: int
    direction: str
    fields: tuple[str, ...]

    def validate(self, declared):
        if (type(self.depth) is not int or not 1 <= self.depth <= 3
                or self.direction not in ("in", "out", "both")
                or len(self.fields) != len(set(self.fields)) or len(self.fields) > 32
                or set(self.fields) - set(declared)):
            raise ValueError("invalid traversal")


@dataclass(frozen=True)
class Work:
    repository: str
    system: str
    identifier: str


@dataclass(frozen=True)
class Edge:
    identity: tuple
    origin: str
    target: str | Work | None
    field: str
    evidence: dict

    @classmethod
    def reference(cls, subject, pointer):
        target = None
        if pointer["status"] == "resolved":
            target = pointer["target"]["id"]
        elif pointer["status"] == "external":
            work = pointer["literal"]
            target = Work(pointer["repository"], work["system"], work["id"])
        # Parallel mentions, including repeated list members, are distinct evidence.
        return cls((subject, pointer["field"], pointer["position"]), subject,
                   target, pointer["field"], dict(reference=pointer))


def walk(query: Query, adjacent: Callable[[str | Work, str], Iterable[Edge]]):
    """Breadth first. Each connection is reported once, in its original orientation."""
    distances = {query.subject: 0}
    steps = []
    followed = set()
    ring = [query.subject]
    for distance in range(1, query.depth + 1):
        next_ring = []
        for here in ring:
            for edge in adjacent(here, query.direction):
                if query.fields and edge.field not in query.fields:
                    continue
                if edge.identity in followed:
                    continue
                if here == edge.origin and query.direction != "in":
                    direction, there = "out", edge.target
                elif here == edge.target and query.direction != "out":
                    direction, there = "in", edge.origin
                else:
                    continue
                if len(steps) >= 256:
                    raise TooBroad()
                step = dict(origin=edge.origin, field=edge.field, distance=distance,
                            direction=direction, **edge.evidence)
                if isinstance(edge.target, str):
                    step["target"] = edge.target
                followed.add(edge.identity)
                steps.append(step)
                if there is not None and there not in distances:
                    if len(distances) >= 128:
                        raise TooBroad()
                    distances[there] = distance
                    next_ring.append(there)
        ring = next_ring
        if not ring:
            break
    return {key: n for key, n in distances.items() if isinstance(key, str)}, steps
