"""A read never changes the task handoff or publishes a derived assertion."""
from typing import Iterable, Protocol

from around_domain import Edge, Query, Work, walk


class ImpactView(Protocol):
    def item(self, subject: str) -> dict | None: ...
    def adjacent(self, node: str | Work, direction: str) -> Iterable[Edge]: ...


def read(query: Query, view: ImpactView, catalog: dict) -> dict | None:
    fields = {r["id"] for r in catalog["relations"]}
    fields.update(ref["field"] for c in catalog["concepts"] for ref in c.get("references", ()))
    query.validate(fields)
    if view.item(query.subject) is None:
        return None
    distances, steps = walk(query, view.adjacent)
    items = []
    for key, distance in distances.items():
        item = view.item(key)
        if item is None:
            # A view that cannot substantiate an endpoint must not release the path.
            return None
        items.append(dict(item, distance=distance))
    return dict(id=query.subject, version=catalog["version"], depth=query.depth,
                direction=query.direction, fields=list(query.fields), items=items, steps=steps)
