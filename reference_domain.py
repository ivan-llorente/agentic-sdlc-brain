"""Declared outbound references. Their literal is independent of any current occupant."""
from dataclasses import dataclass
from typing import Mapping

from batch_domain import Base, Rejection, safe
from catalog_domain import TypeProfile
from key_domain import LogicalKey


@dataclass(frozen=True)
class Pointer:
    field: str
    position: int
    by: str
    literal: dict
    repository: str | None
    context: dict[str, str]
    key: LogicalKey | None = None

    def matches(self, item: dict, profile: TypeProfile) -> bool:
        if item["type"] != self.literal["type"]:
            return False
        key = profile.identity.identify(item["values"])
        if key.repository != self.repository:
            return False
        if any(item["values"][k] != v for k, v in self.context.items()):
            return False
        if self.by == "name":
            return item["values"][profile.names] == self.literal["name"]
        if self.by == "revision":
            return (item["id"], item["revision"]) == (self.literal["id"], self.literal["revision"])
        return key == self.key


def declare(kind: str, values: dict, raw: dict, profiles: Mapping[str, TypeProfile],
            position: int | None = None) -> tuple[Pointer, ...]:
    """Validate a whole set against one catalog. Never query possible destinations on write."""
    source = profiles[kind]
    repository = source.identity.identify(values).repository
    if not isinstance(raw, dict) or raw.keys() - {d.field for d in source.references}:
        raise Rejection("invalid_reference", position)
    pointers = []
    for field in source.references:
        if field.field not in raw:
            continue
        value = raw[field.field]
        entries = value if field.cardinality == "many" else [value]
        if not isinstance(entries, list) or len(pointers) + len(entries) > 128:
            raise Rejection("invalid_reference", position)
        context = {key: values[key] for key in field.within}
        for offset, entry in enumerate(entries, 1):
            try:
                if not isinstance(entry, dict):
                    raise ValueError()
                if field.by == "work":
                    if entry.keys() != {"system", "id"}:
                        raise ValueError()
                    for text in entry.values():
                        safe(text, 120, position)
                    pointers.append(Pointer(field.field, offset, field.by, entry, repository, {}))
                    continue
                if entry.get("type") not in field.targets:
                    raise ValueError()
                target = profiles[entry["type"]].identity
                scope = repository if target.repository_field else None
                key = None
                if field.by == "name":
                    if entry.keys() != {"type", "name"}:
                        raise ValueError()
                    safe(entry["name"], 500, position)
                elif field.by == "revision":
                    Base.parse({k: v for k, v in entry.items() if k != "type"}, position)
                else:
                    if target.cardinality == "one":
                        if entry.keys() != {"type", "single"} or entry["single"] is not True:
                            raise ValueError()
                    elif entry.keys() != {"type", "key"}:
                        raise ValueError()
                    key = target.resolve(entry.get("key", {}), scope)
                    for key_field, part in key.parts:
                        if isinstance(part, str):
                            safe(part, 500, position)
                        if key_field in context and part != context[key_field]:
                            raise ValueError()
                pointers.append(Pointer(field.field, offset, field.by, entry, scope, context, key))
            except ValueError as exc:
                if isinstance(exc, Rejection) and exc.reason == "sensitive_data":
                    raise
                raise Rejection("invalid_reference", position) from None
    return tuple(pointers)


def resolve(pointer: Pointer, visible, profiles: Mapping[str, TypeProfile]) -> dict:
    """Only currently readable candidates count. A pin cannot follow a new revision."""
    result = dict(field=pointer.field, position=pointer.position, by=pointer.by, direction="out",
                  literal=pointer.literal, repository=pointer.repository, context=pointer.context)
    if pointer.by == "work":
        return dict(result, status="external")
    profile = profiles[pointer.literal["type"]]
    found = None
    for item in visible:
        if pointer.matches(item, profile):
            if found:
                return dict(result, status="ambiguous")
            found = item
    if not found:
        return dict(result, status="unresolved")
    return dict(result, status="resolved",
                target={field: found[field] for field in ("id", "revision", "source", "changed")})
