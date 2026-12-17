"""Identity and location in the knowledge context. Times are normalized UTC instants."""
from dataclasses import dataclass
from typing import Mapping


def require_observed(valid_from: str, now: str) -> None:
    if valid_from > now:
        raise ValueError("future location")


class ContinuityConflict(Exception):
    """The evidence cannot establish a unique continuity."""


@dataclass(frozen=True)
class Location:
    id: str
    revision: int
    field: str
    value: str
    source: str
    valid_from: str | None
    recorded_at: str
    actor: str


@dataclass(frozen=True)
class TimeCut:
    valid_at: str | None = None
    known_at: str | None = None

    def knows(self, stamp: str) -> bool:
        return self.known_at is None or stamp <= self.known_at

    def includes(self, start: str | None) -> bool:
        return start is None or self.valid_at is None or start <= self.valid_at

    def disputed(self, start: str, proposed: str, reviewed: str | None) -> bool:
        return self.includes(start) and self.knows(proposed) and not (reviewed and self.knows(reviewed))


@dataclass(frozen=True)
class LocationHistory:
    subject: str
    entries: tuple[Location, ...]
    withdrawn: bool = False

    def known(self, cut: TimeCut) -> tuple[Location, ...]:
        if self.withdrawn:
            raise ContinuityConflict()
        return tuple(entry for entry in self.entries if cut.knows(entry.recorded_at))

    def resolve(self, cut: TimeCut) -> Location | None:
        entries = self.known(cut)
        if not entries:
            return None  # The original assertion has no separate location history.
        for entry in reversed(entries):
            if cut.includes(entry.valid_from):
                return entry
        raise ContinuityConflict()  # The first location was not yet effective.


@dataclass(frozen=True)
class Basis:
    subject: str
    revision: int
    previous: str

    def matches(self, revision: int, previous: str) -> bool:
        return self.revision == revision and self.previous == previous


@dataclass(frozen=True)
class Move:
    kind: str
    values: Mapping[str, object]
    field: str
    destination: str
    valid_from: str

    def check(self, now: str, previous: Location | None) -> None:
        original = self.values[self.field]
        require_observed(self.valid_from, now)
        if not isinstance(original, str) or original == self.destination:
            raise ValueError("invalid move")
        if previous and (previous.field != self.field or
                         previous.valid_from and previous.valid_from > self.valid_from):
            raise ContinuityConflict()

    @property
    def target(self):
        return {**self.values, self.field: self.destination}
