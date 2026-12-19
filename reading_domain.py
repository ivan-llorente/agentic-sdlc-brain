"""One independently attested reading of a bounded set. No source control or clock."""
from dataclasses import dataclass, field

from batch_domain import Base, Batch, Origin, Proposal, Rejection, safe
from key_domain import Declaration
from reference_domain import declare


@dataclass(frozen=True)
class Observation(Proposal):
    references: dict = field(default_factory=dict)

    def citing(self, raw, profiles, position):
        declare(self.key.kind, self.values, raw, profiles, position)
        return Observation(self.title, self.source, self.values, self.key, self.base, raw)


class ReadingConflict(Exception):
    """The source or the previously owned set no longer matches."""


def advance(expected: int, current: int) -> int:
    if type(expected) is not int or not 0 <= expected < 2**53 - 1:
        raise Rejection("invalid_generation")
    if expected != current:
        raise ReadingConflict()
    return current + 1


@dataclass(frozen=True)
class Scope:
    producer: str
    repository: str
    kind: str

    def __post_init__(self):
        safe(self.producer, 120)
        safe(self.repository, 500)
        safe(self.kind, 48)


@dataclass(frozen=True)
class Integration:
    generation: int
    revision: str

    def __post_init__(self):
        if type(self.generation) is not int or not 1 <= self.generation < 2**53:
            raise Rejection("invalid_generation")

    def require_current(self, current, revision):
        if self != current or self.revision != revision:
            raise ReadingConflict()


@dataclass(frozen=True)
class Coverage:
    scope: Scope
    expected: int
    count: int
    complete: bool
    integration: Integration | None = None

    def check(self, identity: Declaration | None, derived: bool, size: int):
        if (not identity or identity.kind != self.scope.kind
                or identity.scope != "repository" or not derived):
            raise Rejection("invalid_derivation")
        if self.complete is not True or type(self.count) is not int or self.count != size:
            raise Rejection("incomplete_reading")


@dataclass(frozen=True)
class Replacement:
    scope: Scope
    generation: int
    retire: tuple[Base, ...]
    keep: tuple[tuple[Observation, Base | None], ...]


def replace(coverage: Coverage, origin: Origin, items: tuple[Observation, ...],
            previous: int, owners: dict[str, int], occupants: tuple[str | None, ...]) -> Replacement:
    if items:
        Batch(origin, items)  # checks the common scope and duplicate keys
    next_generation = advance(coverage.expected, previous)
    retained = set()
    changes = []
    for item, subject in zip(items, occupants, strict=True):
        if subject is not None:
            if subject not in owners:
                raise ReadingConflict()
            retained.add(subject)
        changes.append((item, Base(subject, owners[subject]) if subject is not None else None))
    retired = tuple(Base(subject, revision) for subject, revision in owners.items() if subject not in retained)
    return Replacement(coverage.scope, next_generation, retired, tuple(changes))
