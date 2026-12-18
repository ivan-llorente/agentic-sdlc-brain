"""One consistent, authorized view of the current source, its declarations and visible targets."""
from typing import Iterable, Mapping, Protocol

from catalog_domain import TypeProfile
from reference_domain import Pointer, declare, resolve


class References(Protocol):
    def source(self, subject: str) -> dict | None: ...
    def profiles(self, version: int) -> Mapping[str, TypeProfile]: ...
    def visible(self, pointer: Pointer) -> Iterable[dict]: ...


def read(subject: str, view: References) -> dict | None:
    source = view.source(subject)
    if source is None:
        return None
    profiles = view.profiles(source["version"])
    pointers = declare(source["type"], source["values"], source["references"], profiles)
    origin = {k: v for k, v in source.items() if k not in ("references", "values")}
    return dict(origin=origin, references=[resolve(p, view.visible(p) if p.by != "work" else (), profiles)
                                           for p in pointers])
