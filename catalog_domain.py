"""Meaning of a type declaration, independently of storage and transport."""
from dataclasses import dataclass
import re
from typing import Mapping

from key_domain import Declaration, KeyConflict, protect_declaration

IDENTIFIER = re.compile(r"[a-z][a-z0-9_-]{0,47}")
ORIGINS = ("derived", "reported", "accepted", "norm")


@dataclass(frozen=True)
class Reference:
    field: str
    targets: tuple[str, ...]
    cardinality: str
    by: str
    within: tuple[str, ...] = ()

    def __post_init__(self):
        if not isinstance(self.field, str) or not IDENTIFIER.fullmatch(self.field):
            raise ValueError("reference field")
        if self.cardinality not in ("one", "many") or self.by not in ("key", "name", "revision", "work"):
            raise ValueError("reference shape")
        if (any(not isinstance(k, str) or not IDENTIFIER.fullmatch(k) for k in self.within)
                or len(set(self.within)) != len(self.within)):
            raise ValueError("invalid scope fields")
        if self.by == "work":
            if self.targets or self.within:
                raise ValueError("external work inherits scope")
            return
        if (not 1 <= len(self.targets) <= 128
                or any(not isinstance(t, str) or not IDENTIFIER.fullmatch(t) for t in self.targets)
                or len(set(self.targets)) != len(self.targets)):
            raise ValueError("reference targets")


@dataclass(frozen=True)
class TypeProfile:
    identity: Declaration | None
    origin: str | None
    names: str | None
    references: tuple[Reference, ...]
    properties: frozenset[str]
    required_text: frozenset[str]

    def validate(self, publication: Mapping[str, "TypeProfile"]):
        if not self.identity and (self.origin is not None or self.names is not None or self.references):
            raise ValueError("profile requires a declared identity")
        if self.origin is not None and self.origin not in ORIGINS:
            raise ValueError("origin")
        if self.names is not None and (self.names not in self.required_text
                                       or self.names == self.identity.repository_field):
            raise ValueError("naming requires a mandatory text property")
        fields = {ref.field for ref in self.references}
        if len(self.references) > 32 or len(fields) != len(self.references) or fields.intersection(self.properties):
            raise ValueError("duplicate or excessive reference fields")
        for ref in self.references:
            for target in ref.targets:
                destination = publication.get(target)
                if not destination or not destination.identity:
                    raise ValueError("unknown or unaddressable target type")
                if any(k not in self.required_text or k not in destination.required_text or
                       k in (self.identity.repository_field, destination.identity.repository_field)
                       for k in ref.within):
                    raise ValueError("context requires matching mandatory text fields")
                if ref.by == "name" and not destination.names:
                    raise ValueError("target has no naming field")
                if self.identity.scope == "organization" and destination.identity.scope == "repository":
                    raise ValueError("reference lacks a repository context")

    def preserve(self, previous: "TypeProfile"):
        protect_declaration(previous.identity, self.identity)
        if (self.origin != previous.origin or self.names != previous.names
                or self.references[:len(previous.references)] != previous.references):
            raise KeyConflict("profile migration required")
