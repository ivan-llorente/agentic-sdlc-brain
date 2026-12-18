"""Prepare the whole batch before staging any member. No review operation is exposed."""
from typing import Protocol

from batch_domain import Batch, Origin, Proposal, Rejection
from key_domain import Declaration


class Catalog(Protocol):
    def identity(self, kind: str) -> Declaration | None: ...
    def validate(self, kind: str, values: dict) -> None: ...


class Staging(Protocol):
    def stage(self, batch: Batch) -> dict: ...


def submit(origin: Origin, items: list, catalog: Catalog, staging: Staging) -> dict:
    proposals = []
    for position, item in enumerate(items, 1):
        if not isinstance(item, dict) or set(item) != {"type", "title", "source", "values"}:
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
    return staging.stage(Batch(origin, tuple(proposals)))
