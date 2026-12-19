"""Publish only after validating the complete candidate, including forward references."""
from typing import Protocol

from catalog_domain import TypeProfile


class Publication(Protocol):
    def commit(self) -> dict: ...


def publish(previous: dict[str, TypeProfile], candidate: dict[str, TypeProfile],
            publication: Publication) -> dict:
    for name, profile in candidate.items():
        profile.validate(candidate)
        if name in previous:
            profile.preserve(previous[name])
    return publication.commit()
