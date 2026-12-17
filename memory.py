"""One local workspace. Content is immutable, review events are append-only."""
import hashlib
import json
import re
import sqlite3
import unicodedata
from contextlib import closing
from datetime import datetime, timezone
from uuid import uuid4

KINDS = {"ADR", "PDR", "MD"}
TRANSITIONS = {"pending": {"confirmed", "dismissed"}, "confirmed": {"withdrawn"}}


class Conflict(Exception):
    pass


def now():
    return datetime.now(timezone.utc).isoformat()


def field(data, key, limit):
    value = data[key]
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit or "\0" in value:
        raise ValueError(key)
    value.encode("utf-8")
    return value


def fold(value):
    return "".join(c for c in unicodedata.normalize("NFKD", value.casefold())
                   if not unicodedata.combining(c))


class Memory:
    def __init__(self, path, project):
        self.path = path
        self.project = field({"name": project}, "name", 80)
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS workspace(name TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS record(
                    id TEXT PRIMARY KEY, kind TEXT, title TEXT, body TEXT, source TEXT,
                    created TEXT, channel TEXT);
                CREATE TABLE IF NOT EXISTS proposal_receipt(
                    channel TEXT, request_id TEXT, digest TEXT NOT NULL, id TEXT REFERENCES record(id),
                    PRIMARY KEY(channel, request_id));
                CREATE TABLE IF NOT EXISTS review(
                    id TEXT REFERENCES record(id), revision INTEGER,
                    state TEXT, changed TEXT, actor TEXT, PRIMARY KEY(id,revision));
                CREATE VIEW IF NOT EXISTS current_record AS
                    SELECT record.*, revision, state, changed, actor
                    FROM record JOIN review USING(id)
                    WHERE revision = (SELECT max(r.revision) FROM review r WHERE r.id=record.id);
            """)
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT name FROM workspace").fetchone()
            if row and row[0] != project:
                raise ValueError("Choose a separate data directory for each project")
            db.execute("INSERT OR IGNORE INTO workspace VALUES (?)", (project,))

    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        if db.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            db.close()
            raise sqlite3.DatabaseError("Foreign keys required")
        return db

    def propose(self, data, channel):
        request = data.get("request_id")
        if "request_id" in data:
            if not isinstance(request, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", request):
                raise ValueError("request")
            data = {k: v for k, v in data.items() if k != "request_id"}
        if set(data) != {"title", "body", "kind", "source"} or data["kind"] not in KINDS:
            raise ValueError()
        key, created = str(uuid4()), now()
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if request:
                digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
                prior = db.execute("SELECT digest,id FROM proposal_receipt WHERE channel=? AND request_id=?",
                                   (channel, request)).fetchone()
                if prior:
                    if prior["digest"] != digest:
                        raise Conflict()
                    return {"id": prior["id"], "revision": 1, "state": "pending", "replayed": True}
            db.execute("INSERT INTO record VALUES (?,?,?,?,?,?,?)", (
                key, data["kind"], field(data, "title", 140), field(data, "body", 6000),
                field(data, "source", 300), created, channel))
            db.execute("INSERT INTO review VALUES (?,1,'pending',?,?)", (key, created, channel))
            if request:
                db.execute("INSERT INTO proposal_receipt VALUES (?,?,?,?)", (channel, request, digest, key))
        return {"id": key, "revision": 1, "state": "pending"}

    def review(self, data):
        if set(data) != {"id", "revision", "state"} or type(data["revision"]) is not int:
            raise ValueError()
        key, target = field(data, "id", 36), field(data, "state", 16)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM current_record WHERE id=?", (key,)).fetchone()
            if not row or row["revision"] != data["revision"] or target not in TRANSITIONS.get(row["state"], ()):
                raise Conflict()
            rev = row["revision"] + 1
            db.execute("INSERT INTO review VALUES (?,?,?,?,'local-reviewer')", (key, rev, target, now()))
        return {"id": key, "revision": rev, "state": target}

    def find(self, query="", pending=False):
        state = "pending" if pending else "confirmed"
        with closing(self.connect()) as db:
            rows = db.execute("SELECT * FROM current_record WHERE state=? ORDER BY changed DESC", (state,))
            for row in rows:
                content = fold(" ".join(row[k] for k in ("id", "title", "body", "source", "kind")))
                if all(word in content for word in fold(query).split()):
                    yield dict(row)
