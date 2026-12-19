"""Outbound references live on the exact revision in a technical reading."""
import json

from catalog_adapter import profile
from key_adapter import SQLiteKeyIndex

DDL = """
CREATE TABLE IF NOT EXISTS reading_references(
    subject TEXT NOT NULL, revision INTEGER NOT NULL, document TEXT NOT NULL,
    PRIMARY KEY(subject,revision),
    FOREIGN KEY(subject,revision) REFERENCES reading_member(subject,revision));
"""


def record(db, subject, revision, references):
    if references:
        for table in ("transition_log", "code_reading", "catalog"):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS require_references_{table} BEFORE INSERT ON {table}
                           BEGIN SELECT supports_references(); END""")
        db.execute("INSERT INTO reading_references VALUES(?,?,?)",
                   (subject, revision, json.dumps(references)))


class SQLiteReferences:
    def __init__(self, db):
        self.db = db
        self.keys = SQLiteKeyIndex(db)
        self.names = {}

    def profiles(self, version):
        raw = self.db.execute("SELECT document FROM catalog WHERE version=?", (version,)).fetchone()
        return {entry["id"]: profile(entry) for entry in json.loads(raw["document"])["concepts"]}

    def source(self, subject):
        item = self.keys.visible(subject)
        if not item or "reading" not in item:
            return None
        row = self.db.execute("""SELECT r.repository,r.producer,r.source_revision,r.received_at,p.document
            FROM code_reading r JOIN reading_member m ON r.id=m.reading_id
            LEFT JOIN reading_references p ON p.subject=m.subject AND p.revision=m.revision
            WHERE m.subject=? AND m.revision=?""", (subject, item["revision"])).fetchone()
        origin = {k: item[k] for k in ("id", "revision", "version", "title", "type", "values", "source", "reading")}
        return dict(origin, **{k: row[k] for k in ("repository", "producer", "source_revision", "received_at")},
                    references=json.loads(row["document"]) if row["document"] else {})

    def targets(self, kind, ids):
        for subject in ids:
            item = self.keys.visible(subject)
            if item and item["type"] == kind:
                stamp = self.db.execute("SELECT changed FROM latest_assertion WHERE id=?", (subject,)).fetchone()
                yield dict(item, changed=stamp["changed"])

    def visible(self, pointer):
        kind = pointer.literal["type"]
        if pointer.by == "revision":
            return self.targets(kind, [pointer.literal["id"]])
        if pointer.by == "key":
            subject = self.keys.lookup(pointer.key)
            return self.targets(kind, [subject]) if subject else ()
        if kind not in self.names:
            rows = self.db.execute("SELECT id FROM visible_item WHERE type=?", (kind,))
            self.names[kind] = list(self.targets(kind, (row["id"] for row in rows)))
        return self.names[kind]
