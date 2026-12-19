"""One project and one transaction per call. Stable keys do not confer access."""
from typing import Protocol

from draft_domain import Draft, DraftConflict, Record, Verdict, require_digest


class DraftStore(Protocol):
    def load(self, key: str) -> Record | None: ...
    def visible(self, subject: str) -> dict | None: ...
    def insert(self, draft: Draft) -> None: ...
    def record(self, verdict: Verdict) -> None: ...


def availability(store: DraftStore, draft: Draft):
    pin = draft.citation
    return None if pin is None else pin.matches(store.visible(pin.id))


def submit(store: DraftStore, draft: Draft):
    if availability(store, draft) is False:
        raise DraftConflict()
    prior = store.load(draft.id)
    if prior is None:
        store.insert(draft)
    elif prior.draft != draft:
        raise DraftConflict()
    return draft.id


def reopen(store: DraftStore, key: str, verdict: Verdict | None = None):
    require_digest(key)
    current = store.load(key)
    if current is None:
        return None
    if current.draft.id != key:
        raise DraftConflict()
    visible = availability(store, current.draft)
    if verdict is not None:
        decided = current.decide(verdict, visible)
        if decided != current:
            store.record(verdict)
            current = decided
    return current, visible
