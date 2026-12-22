"""Population selection over declared facts. No resolution, traversal or guessed scope."""
from dataclasses import dataclass

from batch_domain import Base
from catalog_domain import Reference, TypeProfile
from key_domain import Component, check_text
from reference_domain import Pointer


@dataclass(frozen=True)
class Kind:
    profile: TypeProfile
    properties: dict[str, Component]

    def references(self, field: str):
        return next((r for r in self.profile.references if r.field == field), None)


def accepts(ref: Reference, literal: dict, kinds: dict[str, Kind]) -> bool:
    """Check a selector against a declaration, without requiring a current target."""
    if not isinstance(literal, dict):
        return False
    if ref.by == "work":
        if set(literal) != {"system", "id"}:
            return False
        for value in literal.values():
            check_text(value, 120)
        return True
    if literal.get("type") not in ref.targets:
        return False
    if ref.by == "name":
        if set(literal) != {"type", "name"}:
            return False
        check_text(literal["name"], 500)
        return True
    if ref.by == "revision":
        if set(literal) != {"type", "id", "revision"}:
            return False
        try:
            Base.parse(dict(id=literal["id"], revision=literal["revision"]), None)
        except ValueError:
            return False
        return True
    identity = kinds[literal["type"]].profile.identity
    if identity.cardinality == "one":
        return set(literal) == {"type", "single"} and literal["single"] is True
    parts = literal.get("key")
    if (set(literal) != {"type", "key"} or not isinstance(parts, dict)
            or set(parts) != {part.name for part in identity.components}):
        return False
    for part in identity.components:
        part.check(parts[part.name])
    return True


@dataclass(frozen=True)
class Condition:
    field: str
    operator: str
    value: object

    def applies(self, source: Kind, kinds: dict[str, Kind]) -> bool:
        prop = source.properties.get(self.field)
        ref = source.references(self.field)
        if self.operator in ("set", "not_set"):
            return self.value is True and (prop is not None or ref is not None)
        if self.operator == "holds":
            return ref is not None and ref.cardinality == "many" and accepts(ref, self.value, kinds)
        if self.operator in ("is", "is_not") and prop:
            try:
                prop.check(self.value)
            except ValueError:
                return False
            return True
        return False

    def matches(self, values: dict, pointers: tuple[Pointer, ...]) -> bool:
        if self.operator == "holds":
            return any(p.field == self.field and p.literal == self.value for p in pointers)
        if self.operator in ("set", "not_set"):
            present = self.field in values or any(p.field == self.field for p in pointers)
            return present == (self.operator == "set")
        # A missing property is not evidence that its value differs.
        return self.field in values and (values[self.field] == self.value) == (self.operator == "is")


@dataclass(frozen=True)
class About:
    target: str
    literal: dict | None
    or_none: bool
    none: bool

    def declared(self, source: Kind):
        return [r for r in source.profile.references if self.target in r.targets]

    def validate(self, sources, kinds):
        refs = [r for kind in sources for r in self.declared(kind)]
        if (self.target not in kinds or not refs or type(self.none) is not bool or type(self.or_none) is not bool
                or self.none and (self.or_none or self.literal is not None)
                or self.or_none and self.literal is None):
            raise ValueError("invalid about")
        if self.literal is not None and (not isinstance(self.literal, dict)
                or self.literal.get("type") != self.target
                or not any(accepts(r, self.literal, kinds) for r in refs)):
            raise ValueError("invalid selector")

    def matches(self, pointers):
        declared = [p for p in pointers if p.literal.get("type") == self.target]
        if not declared:
            return self.none or self.or_none
        return not self.none and (self.literal is None or any(p.literal == self.literal for p in declared))


@dataclass(frozen=True)
class Query:
    types: tuple[str, ...]
    repositories: tuple[str, ...]
    where: tuple[Condition, ...]
    about: About | None
    limit: int

    def eligible(self, kinds: dict[str, Kind]) -> set[str]:
        if (not 1 <= len(self.types) <= 128 or not set(self.types) <= kinds.keys()
                or len(set(self.types)) != len(self.types)
                or len(self.repositories) > 128 or len(set(self.repositories)) != len(self.repositories)
                or type(self.limit) is not int or not 1 <= self.limit <= 100 or len(self.where) > 32):
            raise ValueError("invalid selection")
        for repository in self.repositories:
            check_text(repository, 500)
        selected = set(self.types)
        for condition in self.where:
            applicable = {t for t in self.types if condition.applies(kinds[t], kinds)}
            if not applicable:
                raise ValueError("unknown field or incompatible condition")
            selected &= applicable
        if self.about:
            self.about.validate([kinds[t] for t in self.types], kinds)
            selected = {t for t in selected if self.about.declared(kinds[t])}
        return selected

    def matches(self, values: dict, pointers: tuple[Pointer, ...]) -> bool:
        return (all(condition.matches(values, pointers) for condition in self.where)
                and (self.about is None or self.about.matches(pointers)))

    def evidence(self, pointers):
        fields = {condition.field for condition in self.where}
        return [dict(field=p.field, position=p.position, by=p.by, literal=p.literal,
                     repository=p.repository, context=p.context) for p in pointers
                if p.field in fields or (self.about and p.literal.get("type") == self.about.target)]
