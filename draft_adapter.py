"""Translate private review envelopes. All visibility checks use the same SQLite snapshot."""
from dataclasses import asdict
import json

import draft_application
from draft_domain import Citation, Draft, DraftConflict, Record, Verdict, fingerprint, require_digest
from key_adapter import SQLiteKeyIndex
from vocabulary import exact

DDL = """
CREATE TABLE IF NOT EXISTS private_draft(
    id TEXT PRIMARY KEY, payload TEXT NOT NULL, received TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS draft_verdict(
    draft_id TEXT PRIMARY KEY REFERENCES private_draft(id),
    payload TEXT NOT NULL, checksum TEXT NOT NULL, received TEXT NOT NULL);
"""


def parse(data):
    pin = data["citation"]
    return Draft(**{**data, "citation": None if pin is None else Citation(**pin)})


class SQLiteDrafts:
    def __init__(self, db, project, received):
        self.db = db
        self.project = project
        self.received = received

    def visible(self, subject):
        return SQLiteKeyIndex(self.db).visible(subject)

    def load(self, key):
        row = self.db.execute("""SELECT d.payload, v.payload AS verdict, v.checksum
            FROM private_draft d LEFT JOIN draft_verdict v ON d.id=v.draft_id
            WHERE d.id=?""", (key,)).fetchone()
        if row is None:
            return None
        draft = parse(json.loads(row["payload"]))
        if draft.id != key or draft.project != self.project:
            raise DraftConflict()
        verdict = None
        if row["verdict"] is not None:
            verdict = Verdict(**json.loads(row["verdict"]))
            if fingerprint(asdict(verdict)) != row["checksum"]:
                raise DraftConflict()
        return Record(draft, verdict)

    def insert(self, draft):
        self.db.execute("INSERT INTO private_draft VALUES(?,?,?)",
                        (draft.id, json.dumps(asdict(draft)), self.received))

    def record(self, verdict):
        data = asdict(verdict)
        self.db.execute("INSERT INTO draft_verdict VALUES(?,?,?,?)",
                        (verdict.draft_id, json.dumps(data), fingerprint(data), self.received))

    def page(self, after):
        if after is not None:
            require_digest(after)
        rows = self.db.execute("SELECT id FROM private_draft WHERE id>? ORDER BY id LIMIT 101",
                               (after or "",)).fetchall()
        return dict(ids=[r["id"] for r in rows[:100]], more=len(rows) > 100)


def handle(store, operation, data):
    if operation == "drafts":
        return dict(id=draft_application.submit(store, parse(data)))
    if operation == "drafts/list":
        exact(data, "project after")
        return store.page(data["after"])
    if operation == "drafts/get":
        exact(data, "project id")
        result = draft_application.reopen(store, data["id"])
    elif operation == "drafts/review":
        exact(data, "project verdict")
        verdict = Verdict(**data["verdict"])
        result = draft_application.reopen(store, verdict.draft_id, verdict)
    else:
        raise ValueError("unknown route")
    if result is None:
        return None
    record, visible = result
    verdict = asdict(record.verdict) if record.verdict else None
    return dict(draft=asdict(record.draft), citation_visible=visible,
                verdict=verdict, checksum=fingerprint(verdict))
