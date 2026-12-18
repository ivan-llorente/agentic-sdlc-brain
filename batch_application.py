"""Separate atomic submission and individual content review use cases."""
from typing import Protocol

from batch_domain import Base, Batch, Current, Origin, Proposal, Rejection, applicable, decide
from key_domain import Declaration


class Catalog(Protocol):
    def identity(self, kind: str) -> Declaration | None: ...
    def validate(self, kind: str, values: dict) -> None: ...


class Staging(Protocol):
    def current(self, proposal: Proposal) -> Current | None: ...
    def stage(self, batch: Batch) -> dict: ...


def submit(origin: Origin, items: list, catalog: Catalog, staging: Staging) -> dict:
    proposals = []
    for position, item in enumerate(items, 1):
        if not isinstance(item, dict) or set(item) - {"base"} != {"type", "title", "source", "values"}:
            raise Rejection("invalid_item", position)
        kind = item["type"]
        identity = catalog.identity(kind) if isinstance(kind, str) else None
        if not identity:
            raise Rejection("undeclared_identity", position)
        proposal = Proposal.prepare(identity, origin, item, position)
        try:
            catalog.validate(kind, proposal.values)
        except ValueError:
            raise Rejection("invalid_values", position) from None
        proposals.append(proposal)
    batch = Batch(origin, tuple(proposals))
    for position, proposal in enumerate(batch.proposals, 1):
        if proposal.base and not applicable(proposal, staging.current(proposal)):
            raise Rejection("base_unavailable", position)
    return staging.stage(batch)


class Revisions(Protocol):
    def current(self, proposal: Proposal) -> Current | None: ...
    def record(self, updated: Base | None) -> None: ...


def review(proposal: Proposal, state: str, revisions: Revisions) -> Base | None:
    updated = decide(proposal, revisions.current(proposal), state)
    revisions.record(updated)
    return updated
