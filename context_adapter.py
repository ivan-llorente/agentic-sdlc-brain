"""Host-only grants and adapters for a single task reader. No credentials on disk."""
import hashlib
import secrets
from threading import Lock

import context_application
import locations
from batch_domain import Base
from context_domain import Denied, Grant, Selector
from knowledge import Missing, visible
from task_context import snapshot
from vocabulary import exact

PREFIX = "ctx."  # Outside the alphabets of the project and producer credentials.


def _selector(raw):
    exact(raw, "type values")
    return Selector.create(raw["type"], raw["values"])


def _digest(token):
    return hashlib.sha256(token.encode("ascii")).digest()


class ContextGrants:
    def __init__(self, memory):
        self._memory = memory
        self._grants = {}
        self._lock = Lock()

    def issue(self, selector, root, *, links=(), neighbors=()):
        grant = Grant(self._memory.project, _selector(selector), Base.parse(root, None),
                      frozenset(Base.parse(ref, None) for ref in links),
                      frozenset(Base.parse(ref, None) for ref in neighbors))
        token = PREFIX + secrets.token_urlsafe(32)
        with self._lock:
            self._grants[_digest(token)] = grant
        return token

    def revoke(self, token):
        with self._lock:
            self._grants.pop(_digest(token), None)

    def lookup(self, memory, token):
        with self._lock:
            grant = self._grants.get(_digest(token))
        if memory is not self._memory or grant is None:
            raise Denied()
        return grant


class SQLiteView:
    def __init__(self, db):
        self.db = db

    def item(self, identifier):
        try:
            item = visible(self.db, identifier)
        except Missing:
            return None
        if locations.uncertain(self.db, item, None, None):
            return None
        return item

    def link(self, identifier):
        row = self.db.execute("""SELECT a.id,a.version,a.source,a.revision,a.state,a.actor,a.changed,
                                 e.name AS type,e.src,e.dst,e.src_rev,e.dst_rev
                                 FROM edge e JOIN latest_assertion a USING(id) WHERE a.id=?""",
                              (identifier,)).fetchone()
        return dict(row) if row else None


def restricted_context(memory, grant, data, expected):
    try:
        exact(data, "subjects")
        subjects = data["subjects"]
        if not isinstance(subjects, list) or len(subjects) != 1:
            raise Denied()
        selector = _selector(subjects[0])
    except (ValueError, KeyError, TypeError):
        raise Denied() from None

    def resolve(db, catalog):
        return [context_application.read(grant, memory.project, selector, SQLiteView(db))]

    return snapshot(memory, subjects, expected, resolve)
