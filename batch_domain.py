"""One submission contains only proposals from a single scope."""
from dataclasses import dataclass
import re

from key_domain import Declaration, LogicalKey, check_text


class Rejection(ValueError):
    """Stable public diagnostic. Never put submitted text in the reason."""

    def __init__(self, reason: str, position: int | None = None):
        super().__init__(reason)
        self.reason = reason
        self.position = position


# A conservative first pass over bounded strings, not a general secret scanner.
SENSITIVE = re.compile(
    r"[^\s@]+@[^\s@]+\.[^\s@]+|(?:AKIA|ASIA)[A-Z0-9]{16}|-----BEGIN\b"
    r"|(?:gh[pousr]_|github_pat_|sk[-_])[\w-]{20,}|://[^/\s@]+:[^/\s@]+@"
    r"|\b(?:password|api[_-]?key|token|secret)\s*[:=]\s*\S+|\bbearer\s+\S+",
    re.IGNORECASE,
)


def safe(value, limit, position=None):
    try:
        check_text(value, limit)
    except ValueError:
        raise Rejection("invalid_text", position) from None
    if SENSITIVE.search(value):
        raise Rejection("sensitive_data", position)


@dataclass(frozen=True)
class Origin:
    producer: str
    source_revision: str
    repository: str | None
    observed_at: str | None
    work: tuple[str, str] | None

    def __post_init__(self):
        safe(self.producer, 120)
        safe(self.source_revision, 160)
        if self.repository is not None:
            safe(self.repository, 500)
        if self.work is not None:
            for part in self.work:
                safe(part, 120)


@dataclass(frozen=True)
class Proposal:
    title: str
    source: str
    values: dict
    key: LogicalKey
    base: "Base | None" = None

    @classmethod
    def prepare(cls, declaration: Declaration, origin: Origin, fields: dict, position: int):
        values = fields["values"]
        safe(fields["title"], 140, position)
        safe(fields["source"], 300, position)
        if not isinstance(values, dict):
            raise Rejection("invalid_values", position)
        for value in values.values():
            if isinstance(value, str):
                safe(value, 500, position)
        if any(part.name not in values for part in declaration.components):
            raise Rejection("incomplete_key", position)
        if declaration.repository_field and declaration.repository_field not in values:
            raise Rejection("wrong_scope", position)
        try:
            key = declaration.identify(values)
        except ValueError:
            raise Rejection("invalid_key", position) from None
        if key.repository != origin.repository:
            raise Rejection("wrong_scope", position)
        base = Base.parse(fields["base"], position) if "base" in fields else None
        return cls(fields["title"], fields["source"], values, key, base)


@dataclass(frozen=True)
class Batch:
    origin: Origin
    proposals: tuple[Proposal, ...]

    def __post_init__(self):
        if not self.proposals:
            raise Rejection("empty_batch")
        seen = set()
        for position, proposal in enumerate(self.proposals, 1):
            if proposal.key.repository != self.origin.repository:
                raise Rejection("wrong_scope", position)
            if proposal.key in seen:
                raise Rejection("duplicate_key", position)
            seen.add(proposal.key)


@dataclass(frozen=True)
class Base:
    subject: str
    revision: int

    @classmethod
    def parse(cls, raw, position):
        if (not isinstance(raw, dict) or set(raw) != {"id", "revision"}
                or not isinstance(raw["id"], str)
                or not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", raw["id"])
                or type(raw["revision"]) is not int or not 2 <= raw["revision"] < 2**53):
            raise Rejection("invalid_base", position)
        return cls(raw["id"], raw["revision"])


@dataclass(frozen=True)
class Current:
    base: Base
    key: LogicalKey
    location: tuple[str, str] | None = None


def applicable(proposal: Proposal, current: Current | None) -> bool:
    if current is None or proposal.base != current.base or proposal.key != current.key:
        return False
    if current.location:
        field, value = current.location
        return proposal.values.get(field) == value
    return True


class Outdated(Exception):
    """The proposed replacement cannot be applied to this revision."""


def decide(proposal: Proposal, current: Current | None, state: str) -> Base | None:
    if state == "dismissed":
        return None
    if state != "confirmed" or not applicable(proposal, current):
        raise Outdated()
    return Base(current.base.subject, current.base.revision + 1)
