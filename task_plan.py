"""Plan declared reads from task facts. Profiles belong to the trusted composition root."""
from dataclasses import dataclass


class CoverageGap(ValueError):
    """The task or one required read has no unambiguous coverage."""


@dataclass(frozen=True)
class Requirement:
    need: str
    when: frozenset[str]
    reason: str


@dataclass(frozen=True)
class Offer:
    need: str
    kind: str
    title: str
    section: str = ""


@dataclass(frozen=True)
class Read:
    offer: Offer
    reasons: tuple[str, ...]


def needs(facts, requirements):
    """Union applicable needs. Neither order nor a partial match breaks ties."""
    signals = frozenset(facts)
    required = {}
    for rule in requirements:
        if rule.when <= signals:
            if not rule.need or not rule.reason:
                raise CoverageGap()
            required.setdefault(rule.need, set()).add(rule.reason)
    if not required:
        raise CoverageGap()
    return required


def plan(facts, requirements, offers):
    required = needs(facts, requirements)
    catalog = {}
    for item in offers:
        if item.need in required:
            if item.need in catalog or not item.kind or not item.title:
                raise CoverageGap()
            catalog[item.need] = item
    if catalog.keys() != required.keys():
        raise CoverageGap()
    return tuple(Read(catalog[key], tuple(sorted(required[key]))) for key in sorted(required))
