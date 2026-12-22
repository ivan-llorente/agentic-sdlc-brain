"""Resolve a single authorized task in one view, without searching for other matches."""
from typing import Protocol

from context_domain import Grant, Selector, current


class View(Protocol):
    def item(self, identifier: str) -> dict | None: ...
    def link(self, identifier: str) -> dict | None: ...


def read(grant: Grant, project: str, selector: Selector, view: View):
    grant.authorize(project, selector)
    root = view.item(grant.root.subject)
    if not current(grant.root, root) or not selector.matches(root):
        return {"status": "unresolved"}
    edges = []
    for pin in sorted(grant.links, key=lambda p: p.subject):
        link = view.link(pin.subject)
        connection = grant.connection(pin, link)
        if connection:
            direction, neighbor = connection
            other = view.item(neighbor.subject)
            if current(neighbor, other):
                edges.append(dict(link, direction=direction, other=other))
    return dict(status="linked" if edges else "no_visible_links", item=root, links=edges)
