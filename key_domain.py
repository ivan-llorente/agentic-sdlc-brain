"""A logical key is scoped to one kind in the current project."""
from dataclasses import dataclass
from typing import Mapping

Scalar = str | int | bool
VALUE_TYPES = {"string": str, "integer": int, "boolean": bool}


class KeyConflict(Exception):
    """Existing identity or ownership would be overwritten."""


def check_text(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or "\0" in value:
        raise ValueError("invalid text")
    value.encode("utf-8")


@dataclass(frozen=True)
class Component:
    name: str
    primitive: str

    def check(self, value: Scalar):
        if type(value) is not VALUE_TYPES[self.primitive]:
            raise ValueError("wrong key type")
        if isinstance(value, str):
            check_text(value, 500)
        elif type(value) is int and abs(value) >= 2**53:
            raise ValueError("integer out of range")


@dataclass(frozen=True)
class LogicalKey:
    kind: str
    repository: str | None
    parts: tuple[tuple[str, Scalar], ...]


@dataclass(frozen=True)
class Declaration:
    kind: str
    practice: str
    owner: str
    scope: str
    repository_field: str | None
    components: tuple[Component, ...]
    cardinality: str = "many"

    @classmethod
    def declare(cls, kind, practice, owner, scope, repository_field, fields, required, cardinality="many"):
        check_text(practice, 80)
        check_text(owner, 80)
        if scope not in ("organization", "repository"):
            raise ValueError("scope")
        if scope == "repository":
            if not isinstance(repository_field, str) or required.get(repository_field) != "string":
                raise ValueError("repository field")
        elif repository_field is not None:
            raise ValueError("unexpected repository field")
        if cardinality not in ("one", "many") or not isinstance(fields, list):
            raise ValueError("cardinality")
        if ((cardinality == "one") != (len(fields) == 0)
                or any(not isinstance(f, str) or f not in required for f in fields)
                or len(fields) != len(set(fields)) or repository_field in fields):
            raise ValueError("key requires distinct mandatory fields")
        return cls(kind, practice, owner, scope, repository_field,
                   tuple(Component(f, required[f]) for f in fields), cardinality)

    def resolve(self, values: Mapping[str, Scalar], repository: str | None) -> LogicalKey:
        if self.repository_field:
            check_text(repository, 500)
        elif repository is not None:
            raise ValueError("unexpected repository")
        if not isinstance(values, Mapping) or set(values) != {part.name for part in self.components}:
            raise ValueError("incomplete or extra fields")
        for part in self.components:
            part.check(values[part.name])
        return LogicalKey(self.kind, repository, tuple((p.name, values[p.name]) for p in self.components))

    def identify(self, attributes: Mapping[str, Scalar]) -> LogicalKey:
        repository = attributes[self.repository_field] if self.repository_field else None
        return self.resolve({p.name: attributes[p.name] for p in self.components}, repository)

    def check_location(self, field: str):
        if field == self.repository_field or any(field == p.name for p in self.components):
            raise KeyConflict("changing a key requires an explicit migration")


def protect_declaration(previous: Declaration | None, candidate: Declaration | None):
    # Includes attempts to reassign a type, change scope or key an existing unkeyed type.
    if previous != candidate:
        raise KeyConflict("incompatible identity declaration")
