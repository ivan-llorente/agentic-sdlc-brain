"""One ordered, authorized population in one consistent view."""
from typing import Iterable, Protocol

from find_domain import Kind, Query
from reference_domain import declare


class Population(Protocol):
    def visible(self, types: set[str]) -> Iterable[dict]: ...


def read(query: Query, population: Population, kinds: dict[str, Kind]) -> dict:
    eligible = query.eligible(kinds)
    profiles = {name: kind.profile for name, kind in kinds.items()}
    items = []
    for row in population.visible(eligible):
        kind, values = row["type"], row["values"]
        if kind not in eligible:
            continue
        identity = profiles[kind].identity
        key = identity.identify(values) if identity else None
        repository = key.repository if key else None
        if query.repositories and repository not in query.repositories:
            continue
        pointers = declare(kind, values, row["references"], profiles) if row.get("references") else ()
        if not query.matches(values, pointers):
            continue
        if len(items) == query.limit:
            return dict(limit=query.limit, more=True, items=items)
        item = {k: row[k] for k in ("id", "revision", "version", "title", "source", "type", "values")}
        if key:
            item.update(repository=repository, key=dict(key.parts))
        if "reading" in row:
            item.update({k: row[k] for k in ("reading", "producer", "source_revision", "received_at")})
        if "location" in row:
            item["location"] = {k: row["location"][k] for k in ("id", "revision", "field", "source")}
        items.append(dict(item, declarations=query.evidence(pointers)))
    return dict(limit=query.limit, more=False, items=items)
