"""Use cases for logical keys. The caller supplies one transaction-scoped port."""
from typing import Protocol

from key_domain import Declaration, KeyConflict, LogicalKey


class KeyIndex(Protocol):
    def lookup(self, key: LogicalKey) -> str | None: ...
    def claim(self, key: LogicalKey, subject: str) -> None: ...
    def release(self, subject: str) -> None: ...
    def visible(self, subject: str) -> dict | None: ...


def confirm(index: KeyIndex, declaration: Declaration, subject: str, attributes: dict):
    key = declaration.identify(attributes)
    if index.lookup(key) is not None:
        raise KeyConflict("already claimed")
    index.claim(key, subject)


def withdraw(index: KeyIndex, subject: str):
    index.release(subject)


def get(index: KeyIndex, declaration: Declaration, parts: dict, repository: str | None):
    key = declaration.resolve(parts, repository)
    subject = index.lookup(key)
    item = index.visible(subject) if subject is not None else None
    if item is None or item["type"] != key.kind or declaration.identify(item["values"]) != key:
        return None
    return dict(item, key=dict(key.parts), scope=declaration.scope, repository=repository,
                practice=declaration.practice, owner=declaration.owner)
