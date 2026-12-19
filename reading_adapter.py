"""The operator owns grants. Reading evidence, keys, marks and receipt share one transaction."""
import hashlib
import json
from pathlib import Path
import re
import secrets
from uuid import uuid4

import reading_application
import reference_adapter
from batch_domain import Origin, Rejection, safe
from batch_adapter import PublishedTypes
from key_adapter import SQLiteKeyIndex
from memory import Conflict
from reading_domain import Coverage, Integration, ReadingConflict, Scope, advance
from vocabulary import exact

DDL = """
CREATE TABLE IF NOT EXISTS code_reading(
    id TEXT PRIMARY KEY NOT NULL, repository TEXT NOT NULL, kind TEXT NOT NULL, producer TEXT NOT NULL,
    generation INTEGER NOT NULL CHECK(generation>0), source_revision TEXT NOT NULL, received_at TEXT NOT NULL,
    size INTEGER NOT NULL CHECK(size>=0), actor TEXT NOT NULL, request_id TEXT NOT NULL,
    version INTEGER NOT NULL, attestation TEXT NOT NULL,
    UNIQUE(repository,kind,producer,generation),
    FOREIGN KEY(version,kind) REFERENCES concept(version,name),
    FOREIGN KEY(actor,request_id) REFERENCES receipt(actor,request_id) DEFERRABLE INITIALLY DEFERRED);
CREATE TABLE IF NOT EXISTS reading_member(
    reading_id TEXT NOT NULL REFERENCES code_reading, subject TEXT NOT NULL, revision INTEGER NOT NULL,
    PRIMARY KEY(subject,revision), UNIQUE(reading_id,subject),
    FOREIGN KEY(subject,revision) REFERENCES endpoint(id,revision));
CREATE TABLE IF NOT EXISTS integration_mark(
    repository TEXT NOT NULL, generation INTEGER NOT NULL CHECK(generation>0),
    source_revision TEXT NOT NULL, source TEXT NOT NULL, actor TEXT NOT NULL,
    request_id TEXT NOT NULL, received_at TEXT NOT NULL, PRIMARY KEY(repository,generation),
    FOREIGN KEY(actor,request_id) REFERENCES receipt(actor,request_id) DEFERRABLE INITIALLY DEFERRED);
"""


def _unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError()
    return dict(pairs)


def authorize(memory, token, data):
    """Re-check even for receipt recovery. No permissions come from a submitted label."""
    if not isinstance(token, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{32,128}", token):
        raise PermissionError()
    try:
        folder = Path(memory.path).parent
        file = folder / "derived.json"
        if file.is_symlink() or not file.is_file():
            raise PermissionError()
        config = json.loads(file.read_text(encoding="utf-8"), object_pairs_hook=_unique)
        exact(config, "project grants")
        if config["project"] != memory.project or not isinstance(config["grants"], list):
            raise PermissionError()
        scope = Scope(data["producer"], data["repository"], data["snapshot"]["type"])
        fingerprint = hashlib.sha256(token.encode()).hexdigest()
        found = []
        for g in config["grants"]:
            exact(g, "token_sha256 producer repository type digest")
            if not all(re.fullmatch(r"[a-f0-9]{64}", g[k]) for k in ("token_sha256", "digest")):
                raise PermissionError()
            if (secrets.compare_digest(g["token_sha256"], fingerprint)
                    and Scope(g["producer"], g["repository"], g["type"]) == scope):
                found.append(g["digest"])
        if len(found) != 1:
            raise PermissionError()
        return scope, found[0]
    except (OSError, KeyError, TypeError, ValueError, RecursionError):
        raise PermissionError() from None


def integration(db, data, actor, received):
    exact(data, "request_id version repository source_revision source generation")
    for field, limit in (("repository", 500), ("source_revision", 160), ("source", 300)):
        safe(data[field], limit)
    previous = db.execute("SELECT max(generation) FROM integration_mark WHERE repository=?",
                          (data["repository"],)).fetchone()[0] or 0
    try:
        generation = advance(data["generation"], previous)
    except ReadingConflict:
        raise Conflict() from None
    db.execute("INSERT INTO integration_mark VALUES(?,?,?,?,?,?,?)",
               (data["repository"], generation, data["source_revision"], data["source"],
                actor, data["request_id"], received))
    return dict(repository=data["repository"], generation=generation, source_revision=data["source_revision"])


def _integrated(db, repository):
    row = db.execute("""SELECT generation,source_revision FROM integration_mark
                        WHERE repository=? ORDER BY generation DESC LIMIT 1""", (repository,)).fetchone()
    return Integration(*row) if row else None


def sync_status(db, params):
    """Both marks in the caller's read transaction, including repositories without readings."""
    exact(params, "repository producer type")
    scope = Scope(params["producer"], params["repository"], params["type"])
    integration = _integrated(db, scope.repository)
    row = db.execute("""SELECT id,source_revision,generation,size AS count,attestation AS snapshot_sha256
                        FROM code_reading WHERE repository=? AND kind=? AND producer=?
                        ORDER BY generation DESC LIMIT 1""",
                     (scope.repository, scope.kind, scope.producer)).fetchone()
    return dict(scope=params, reading=dict(row) if row else None,
                integration=dict(source_revision=integration.revision, generation=integration.generation)
                if integration else None)


def latest(db):
    rows = db.execute("""SELECT r.id,r.repository,r.kind AS type,r.producer,r.generation,
                         r.source_revision,r.received_at,r.size AS count,
                         (SELECT i.source_revision FROM integration_mark i WHERE i.repository=r.repository
                          ORDER BY i.generation DESC LIMIT 1) AS integrated
                         FROM code_reading r WHERE r.generation=(
                         SELECT max(generation) FROM code_reading p WHERE p.repository=r.repository AND
                         p.kind=r.kind AND p.producer=r.producer)
                         ORDER BY r.repository,r.kind,r.producer""")
    return [dict(row) for row in rows]


class SQLiteRegister:
    def __init__(self, db, actor, request_id, version, received, digest):
        self.db = db
        self.keys = SQLiteKeyIndex(db)
        self.actor, self.request_id = actor, request_id
        self.version, self.received, self.digest = version, received, digest

    def integrated(self, repository):
        return _integrated(self.db, repository)

    def previous(self, scope):
        row = self.db.execute("""SELECT id,generation,size FROM code_reading
                               WHERE repository=? AND kind=? AND producer=?
                               ORDER BY generation DESC LIMIT 1""",
                              (scope.repository, scope.kind, scope.producer)).fetchone()
        if not row:
            return 0, {}
        owners = dict(self.db.execute("""SELECT m.subject,m.revision FROM reading_member m
            JOIN latest_assertion l ON l.id=m.subject AND l.revision=m.revision AND l.state='confirmed'
            JOIN active_key k ON k.subject=m.subject WHERE m.reading_id=?""", (row["id"],)))
        if len(owners) != row["size"]:
            raise ReadingConflict()
        return row["generation"], owners

    def occupant(self, key):
        return self.keys.lookup(key)

    def transition(self, subject, revision, state):
        self.db.execute("INSERT INTO transition_log VALUES(?,?,?,?,?)",
                        (subject, revision, state, self.actor, self.received))

    def publish(self, origin, replacement):
        self.db.execute("""CREATE TRIGGER IF NOT EXISTS require_readings BEFORE INSERT ON transition_log
                          BEGIN SELECT supports_readings(); END""")
        kind = replacement.scope.kind
        identifier = str(uuid4())
        self.db.execute("INSERT INTO code_reading VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (
            identifier, origin.repository, kind, origin.producer, replacement.generation,
            origin.source_revision, self.received, len(replacement.keep), self.actor,
            self.request_id, self.version, self.digest))
        for base in replacement.retire:
            self.keys.release(base.subject)
            self.transition(base.subject, base.revision + 1, "withdrawn")
        for item, base in replacement.keep:
            evidence = str(uuid4())
            self.db.execute("INSERT INTO assertion VALUES(?,?,?)", (evidence, self.version, item.source))
            self.db.execute("INSERT INTO fact VALUES(?,?,?,?,?)",
                            (evidence, self.version, kind, item.title, json.dumps(item.values)))
            self.transition(evidence, 1, "derived")
            if base:
                self.db.execute("INSERT INTO content_change VALUES(?,?,?)",
                                (evidence, base.subject, base.revision))
                self.transition(evidence, 2, "applied")
                subject, revision = base.subject, base.revision + 1
            else:
                subject, revision = evidence, 2
                self.keys.claim(item.key, subject)
            self.transition(subject, revision, "confirmed")
            self.db.execute("INSERT INTO reading_member VALUES(?,?,?)", (identifier, subject, revision))
            reference_adapter.record(self.db, subject, revision, item.references)
        return dict(id=identifier, request_id=self.request_id, version=self.version,
                    producer=origin.producer, repository=origin.repository, type=kind,
                    source_revision=origin.source_revision, received_at=self.received,
                    generation=replacement.generation, count=len(replacement.keep))


def submit(db, data, actor, current, received, grant):
    exact(data, "version request_id producer repository source_revision items snapshot")
    spec = data["snapshot"]
    guarded = "integration_generation" in spec
    exact(spec, "type complete generation count" + (" integration_generation" if guarded else ""))
    if not isinstance(data["items"], list):
        raise Rejection("invalid_envelope")
    scope, expected = grant
    origin = Origin(data["producer"], data["source_revision"], data["repository"], None, None)
    digest = verify(data, expected)
    integration = Integration(spec["integration_generation"], origin.source_revision) if guarded else None
    coverage = Coverage(scope, spec["generation"], spec["count"], spec["complete"], integration)
    register = SQLiteRegister(db, actor, data["request_id"], current["version"], received, digest)
    try:
        return reading_application.submit(coverage, origin, data["items"], PublishedTypes(current["concepts"]), register)
    except ReadingConflict:
        raise Conflict() from None


def verify(data, expected):
    canonical = json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode()).hexdigest()
    if not secrets.compare_digest(expected, digest):
        raise PermissionError()
    return digest
