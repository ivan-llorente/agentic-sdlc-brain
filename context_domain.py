"""A task reader can follow only expressly granted, current revisions."""
from dataclasses import dataclass

from batch_domain import Base
from key_domain import Scalar, check_text


class Denied(Exception):
    """No information about the grant or the requested resource is public."""


@dataclass(frozen=True)
class Selector:
    kind: str
    # Preserve primitive types in comparisons (True == 1 in Python).
    conditions: tuple[tuple[str, type, Scalar], ...]

    @classmethod
    def create(cls, kind, values):
        check_text(kind, 48)
        if not isinstance(values, dict) or not values:
            raise ValueError("selector")
        conditions = []
        for name, value in values.items():
            check_text(name, 48)
            if type(value) not in (str, bool, int):
                raise ValueError("selector")
            if isinstance(value, str):
                check_text(value, 500)
            conditions.append((name, type(value), value))
        return cls(kind, tuple(sorted(conditions)))

    def matches(self, item):
        return item["type"] == self.kind and all(
            type(item["values"].get(name)) is primitive and item["values"][name] == value
            for name, primitive, value in self.conditions)


def current(pin: Base, record: dict | None):
    return (record is not None and record["state"] == "confirmed"
            and pin.subject == record["id"] and pin.revision == record["revision"]
            and "location" not in record)


@dataclass(frozen=True)
class Grant:
    project: str
    selector: Selector
    root: Base
    links: frozenset[Base]
    neighbors: frozenset[Base]

    def authorize(self, project, selector):
        if project != self.project or selector != self.selector:
            raise Denied()

    def connection(self, pin, link):
        """Check both signed endpoints before consulting the neighbor."""
        if pin not in self.links or not current(pin, link):
            return None
        src = Base(link["src"], link["src_rev"])
        dst = Base(link["dst"], link["dst_rev"])
        if src == self.root and dst in self.neighbors:
            return "out", dst
        if dst == self.root and src in self.neighbors:
            return "in", src
        return None
