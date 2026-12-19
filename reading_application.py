"""The caller provides a consistent snapshot of keys and one atomic publication."""
from typing import Protocol

from batch_domain import Origin, Rejection
from key_domain import Declaration, LogicalKey
from reading_domain import Coverage, Integration, Observation, Replacement, Scope, replace


class Types(Protocol):
    def identity(self, kind: str) -> Declaration | None: ...
    def derived(self, kind: str) -> bool: ...
    def profiles(self) -> dict: ...
    def validate(self, kind: str, values: dict) -> None: ...


class Register(Protocol):
    def integrated(self, repository: str) -> Integration | None: ...
    def previous(self, scope: Scope) -> tuple[int, dict[str, int]]: ...
    def occupant(self, key: LogicalKey) -> str | None: ...
    def publish(self, origin: Origin, replacement: Replacement) -> dict: ...


def submit(coverage: Coverage, origin: Origin, items: list, catalog: Types, register: Register) -> dict:
    kind = coverage.scope.kind
    if origin.producer != coverage.scope.producer or origin.repository != coverage.scope.repository:
        raise PermissionError()
    if coverage.integration is not None:
        coverage.integration.require_current(register.integrated(origin.repository), origin.source_revision)
    identity = catalog.identity(kind)
    coverage.check(identity, catalog.derived(kind), len(items))
    prepared = []
    profiles = None
    for pos, item in enumerate(items, 1):
        if (not isinstance(item, dict) or set(item) - {"references"} != {"type", "title", "source", "values"}
                or item["type"] != kind):
            raise Rejection("invalid_item", pos)
        value = Observation.prepare(identity, origin, item, pos)
        try:
            catalog.validate(kind, value.values)
        except ValueError:
            raise Rejection("invalid_values", pos) from None
        if "references" in item:
            if profiles is None:
                profiles = catalog.profiles()
            value = value.citing(item["references"], profiles, pos)
        prepared.append(value)
    generation, owners = register.previous(coverage.scope)
    occupants = tuple(register.occupant(item.key) for item in prepared)
    plan = replace(coverage, origin, tuple(prepared), generation, owners, occupants)
    return register.publish(origin, plan)
