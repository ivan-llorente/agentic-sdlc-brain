"""HTTP document and transactional SQLite adapters for submission of proposals."""
import json
from uuid import uuid4

import batch_application
from catalog_adapter import profile
import revision_adapter
import withdrawal_adapter
from batch_domain import Origin, Rejection, Withdrawal, safe
from key_adapter import declaration
from locations import instant
from vocabulary import index, validate_values


DDL = """
CREATE TABLE IF NOT EXISTS submission(
    id TEXT PRIMARY KEY NOT NULL, actor TEXT NOT NULL, request_id TEXT NOT NULL,
    version INTEGER NOT NULL REFERENCES catalog, received_at TEXT NOT NULL,
    producer TEXT NOT NULL, source_revision TEXT NOT NULL, repository TEXT,
    observed_at TEXT, work_system TEXT, work_id TEXT,
    size INTEGER NOT NULL CHECK(size > 0),
    UNIQUE(actor,request_id), UNIQUE(id,version),
    FOREIGN KEY(actor,request_id) REFERENCES receipt(actor,request_id) DEFERRABLE INITIALLY DEFERRED);
CREATE TABLE IF NOT EXISTS submission_item(
    batch_id TEXT NOT NULL, position INTEGER NOT NULL CHECK(position > 0),
    subject TEXT NOT NULL UNIQUE REFERENCES fact, version INTEGER NOT NULL,
    PRIMARY KEY(batch_id,position),
    FOREIGN KEY(batch_id,version) REFERENCES submission(id,version),
    FOREIGN KEY(subject,version) REFERENCES assertion(id,version));
"""


class PublishedTypes:
    def __init__(self, concepts):
        self.concepts = index(concepts)

    def profiles(self):
        return {name: profile(entry) for name, entry in self.concepts.items()}

    def identity(self, kind):
        entry = self.concepts.get(kind)
        return declaration(entry) if entry else None

    def derived(self, kind):
        return self.concepts.get(kind, {}).get("origin") == "derived"

    def validate(self, kind, values):
        validate_values(self.concepts[kind], values)


class SQLiteStaging:
    def __init__(self, db, actor, request, version, received):
        self.db = db
        self.actor = actor
        self.request = request
        self.version = version
        self.received = received

    def current(self, proposal):
        if self.db.execute("SELECT 1 FROM reading_member WHERE subject=?", (proposal.base.subject,)).fetchone():
            return None
        return revision_adapter.lookup(self.db, proposal)

    def stage(self, batch):
        # Block a previous writer that could review a member without its provenance.
        self.db.execute("""CREATE TRIGGER IF NOT EXISTS require_batch_review
                        BEFORE INSERT ON transition_log BEGIN SELECT supports_batches(); END""")
        batch_id = str(uuid4())
        origin = batch.origin
        self.db.execute("INSERT INTO submission VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (
            batch_id, self.actor, self.request, self.version, self.received, origin.producer,
            origin.source_revision, origin.repository, origin.observed_at,
            *(origin.work or (None, None)), len(batch.proposals)))
        items = []
        for pos, item in enumerate(batch.proposals, 1):
            subject = str(uuid4())
            self.db.execute("INSERT INTO assertion VALUES(?,?,?)", (subject, self.version, item.source))
            withdrawing = isinstance(item, Withdrawal)
            title, values = ("withdraw", dict(item.key.parts)) if withdrawing else (item.title, item.values)
            self.db.execute("INSERT INTO fact VALUES(?,?,?,?,?)",
                            (subject, self.version, item.key.kind, title, json.dumps(values)))
            self.db.execute("INSERT INTO submission_item VALUES(?,?,?,?)", (batch_id, pos, subject, self.version))
            state = "pending"
            if withdrawing:
                state = "proposed_withdrawal"
                withdrawal_adapter.stage(self.db, subject, item)
            elif item.base:
                state = "proposed_change"
                revision_adapter.stage(self.db, subject, item.base)
            self.db.execute("INSERT INTO transition_log VALUES(?,1,?,?,?)",
                            (subject, state, self.actor, self.received))
            items.append(dict(id=subject, position=pos, revision=1))
        return dict(batch_id=batch_id, request_id=self.request, received_at=self.received,
                    version=self.version, items=items)


def submit(db, data, actor, current, received):
    required = {"version", "request_id", "producer", "source_revision", "items"}
    allowed = required | {"work", "repository", "observed_at"}
    if not required <= data.keys() <= allowed or not isinstance(data["items"], list):
        raise Rejection("invalid_envelope")
    safe(data["request_id"], 64)
    work = None
    if "work" in data:
        if not isinstance(data["work"], dict) or set(data["work"]) != {"system", "id"}:
            raise Rejection("invalid_work")
        work = (data["work"]["system"], data["work"]["id"])
    if "repository" in data and data["repository"] is None:
        raise Rejection("invalid_envelope")
    observed = None
    if "observed_at" in data:
        try:
            observed = instant(data["observed_at"])
        except ValueError:
            raise Rejection("invalid_time") from None
    origin = Origin(data["producer"], data["source_revision"], data.get("repository"), observed, work)
    return batch_application.submit(origin, data["items"], PublishedTypes(current["concepts"]),
                                    SQLiteStaging(db, actor, data["request_id"], current["version"], received))


def add_provenance(db, item, evidence=None):
    """Only for reviewer reads, after checking visibility of this particular item."""
    members = "submitted" if evidence else "submission_item"
    row = db.execute(f"""SELECT b.*, i.position FROM {members} i
                        JOIN submission b ON b.id=i.batch_id WHERE i.subject=?""", (evidence or item["id"],)).fetchone()
    if row:
        info = dict(row)
        system, work_id = info.pop("work_system"), info.pop("work_id")
        if system is not None:
            info["work"] = dict(system=system, id=work_id)
        item["batch"] = info
