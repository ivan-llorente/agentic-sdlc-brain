"""Private material under review. No fact, publication or integration transitions."""
from dataclasses import asdict, dataclass, field
import hashlib
import json
import re

from batch_domain import Base, SENSITIVE


class DraftConflict(Exception):
    pass


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def fingerprint(value):
    return digest(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def require_digest(value):
    if type(value) is not str or not re.fullmatch("[a-f0-9]{64}", value):
        raise ValueError("invalid digest")


# A conservative filter for synthetic fixtures, never a substitute for prior inspection.
_PRIVATE = re.compile(r"password|passwd|secret|credential|prompt|api[ _-]?key|authorization"
                      r"|access[ _-]?key|private[ _-]?key|(?:^|[^a-z])token\b", re.I)


def _screen(text):
    if (type(text) is not str or len(text) > 4096 or not text.isprintable()
            or _PRIVATE.search(text) or SENSITIVE.search(text)):
        raise ValueError("unsuitable draft material")


def _label(text, limit):
    _screen(text)
    if not text or len(text) > limit or text.strip() != text:
        raise ValueError("invalid draft label")


def _inspect(value, depth=0):
    if depth > 24:
        raise ValueError("document too deep")
    if type(value) is str:
        _screen(value)
    elif type(value) is dict:
        for key, part in value.items():
            _screen(key)
            _inspect(part, depth + 1)
    elif type(value) is list:
        for part in value:
            _inspect(part, depth + 1)


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def _document(text):
    if type(text) is not str or not 1 <= len(text.encode()) <= 65536:
        raise ValueError("invalid document size")
    value = json.loads(text, object_pairs_hook=_unique)
    if not value or type(value) is not dict:
        raise ValueError("expected document")
    json.dumps(value, allow_nan=False)
    _inspect(value)


@dataclass(frozen=True)
class Citation:
    id: str
    revision: int
    source_sha256: str

    def __post_init__(self):
        Base.parse(dict(id=self.id, revision=self.revision), None)
        require_digest(self.source_sha256)

    def matches(self, item):
        return bool(item and item["id"] == self.id and item["revision"] == self.revision
                    and digest(item["source"]) == self.source_sha256)


@dataclass(frozen=True, repr=False)
class Draft:
    project: str
    service: str
    repository: str
    source: str
    revision: str
    origin: str
    profile: str
    document: str
    proposal_id: str
    citation: Citation | None

    def __post_init__(self):
        for text, limit in ((self.project, 80), (self.service, 140), (self.repository, 500),
                            (self.source, 140), (self.revision, 140), (self.origin, 500)):
            _label(text, limit)
        require_digest(self.proposal_id)
        if self.citation is not None and type(self.citation) is not Citation:
            raise ValueError("invalid citation")
        _document(self.profile)
        _document(self.document)

    @property
    def id(self):
        return fingerprint(["draft/1", asdict(self)])


@dataclass(frozen=True, repr=False)
class Verdict:
    draft_id: str
    proposal_id: str
    reviewer: str
    decision: str
    reason: str

    def __post_init__(self):
        require_digest(self.draft_id)
        require_digest(self.proposal_id)
        _label(self.reviewer, 140)
        _label(self.reason, 500)
        if self.decision not in ("accepted", "rejected"):
            raise ValueError("explicit decision required")


@dataclass(frozen=True)
class Record:
    draft: Draft
    verdict: Verdict | None = field(default=None, repr=False)

    def __post_init__(self):
        if self.verdict and (self.verdict.draft_id != self.draft.id
                             or self.verdict.proposal_id != self.draft.proposal_id):
            raise DraftConflict()

    def decide(self, verdict, available):
        if self.verdict is not None:
            if self.verdict != verdict:
                raise DraftConflict()
            return self
        if self.draft.citation and not available:
            raise DraftConflict()
        return Record(self.draft, verdict)
