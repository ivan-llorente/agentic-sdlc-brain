"""Operations run inside the caller's unit of work, including the final recheck."""
from typing import Mapping, Protocol

from identity_domain import Basis, ContinuityConflict, Location, Move


class Locations(Protocol):
    def occupants(self, kind: str, values: Mapping[str, object]) -> list[tuple[Basis, Location | None]]: ...
    def stage(self, proposal: str, basis: Basis, move: Move) -> None: ...


def identify(store: Locations, move: Move, now: str) -> Basis:
    matches = store.occupants(move.kind, move.values)
    if len(matches) != 1:
        raise ContinuityConflict()
    basis, prior = matches[0]
    move.check(now, prior)
    if store.occupants(move.kind, move.target):
        raise ContinuityConflict()
    return basis


def verify_initial(store: Locations, kind: str, values: Mapping[str, object]) -> None:
    # A new claim cannot take an address already acquired through a confirmed move.
    if any(basis.subject != basis.previous for basis, _ in store.occupants(kind, values)):
        raise ContinuityConflict()


def propose(store: Locations, key: str, move: Move, now: str) -> None:
    store.stage(key, identify(store, move, now), move)


def verify_confirmation(store: Locations, expected: Basis, move: Move, now: str) -> None:
    if identify(store, move, now) != expected:
        raise ContinuityConflict()
