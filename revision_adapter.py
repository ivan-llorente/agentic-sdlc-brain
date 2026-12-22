"""Append-only content and review projections. The caller owns the transaction."""
import json

import batch_application
from batch_domain import Base, Current, Outdated, Proposal, applicable
from key_adapter import SQLiteKeyIndex, declaration
from memory import Conflict
from vocabulary import exact


def install(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='content_change'").fetchone():
        return
    # Keep every previously signed endpoint. Existing edges retain their exact foreign keys.
    upgrading = db.execute("SELECT 1 FROM sqlite_master WHERE name='endpoint'").fetchone()
    if upgrading:
        db.execute("DROP TRIGGER decision_endpoint")
        db.execute("DROP TRIGGER fact_endpoint")
        db.execute("ALTER TABLE edge RENAME TO old_edge")
        db.execute("ALTER TABLE endpoint RENAME TO old_endpoint")
    db.execute("""CREATE TABLE endpoint(
        id TEXT NOT NULL, revision INTEGER NOT NULL, kind TEXT NOT NULL,
        PRIMARY KEY(id,revision), UNIQUE(id,revision,kind))""")
    db.execute("""CREATE TABLE edge(
        id TEXT PRIMARY KEY, version INTEGER NOT NULL, name TEXT NOT NULL,
        src TEXT NOT NULL, src_rev INTEGER NOT NULL, src_kind TEXT NOT NULL,
        dst TEXT NOT NULL, dst_rev INTEGER NOT NULL, dst_kind TEXT NOT NULL,
        FOREIGN KEY(id,version) REFERENCES assertion(id,version),
        FOREIGN KEY(version,name,src_kind,dst_kind) REFERENCES predicate(version,name,src,dst),
        FOREIGN KEY(src,src_rev,src_kind) REFERENCES endpoint(id,revision,kind),
        FOREIGN KEY(dst,dst_rev,dst_kind) REFERENCES endpoint(id,revision,kind))""")
    if upgrading:
        db.execute("INSERT INTO endpoint SELECT * FROM old_endpoint")
        db.execute("INSERT INTO edge SELECT * FROM old_edge")
        db.execute("DROP TABLE old_edge")
        db.execute("DROP TABLE old_endpoint")
    db.execute("INSERT OR IGNORE INTO endpoint SELECT id,revision,'decision' FROM review WHERE state='confirmed'")
    db.execute("CREATE INDEX outgoing ON edge(src,name)")
    db.execute("CREATE INDEX incoming ON edge(dst,name)")
    db.execute("""CREATE TRIGGER decision_endpoint AFTER INSERT ON review
        WHEN NEW.state='confirmed' BEGIN INSERT INTO endpoint VALUES(NEW.id,NEW.revision,'decision'); END""")
    db.execute("""CREATE TRIGGER fact_endpoint AFTER INSERT ON transition_log
        WHEN NEW.state='confirmed' BEGIN
        INSERT INTO endpoint SELECT id,NEW.revision,kind FROM fact WHERE id=NEW.id; END""")
    db.execute("""CREATE TABLE content_change(
        proposal TEXT PRIMARY KEY REFERENCES fact, subject TEXT NOT NULL REFERENCES fact,
        base INTEGER NOT NULL, CHECK(subject<>proposal),
        FOREIGN KEY(subject,base) REFERENCES endpoint(id,revision))""")
    db.execute("CREATE INDEX changes_for ON content_change(subject,base)")
    db.execute("""CREATE VIEW content_version AS
        SELECT t.id,t.revision,t.changed,t.actor,f.id AS evidence,f.kind,f.version,f.title,f.attributes,a.source
        FROM transition_log t JOIN fact f ON f.id=coalesce((
            SELECT c.proposal FROM content_change c JOIN latest_assertion p ON p.id=c.proposal
            WHERE c.subject=t.id AND c.base=t.revision-1 AND p.state='applied'),t.id)
        JOIN assertion a ON a.id=f.id WHERE t.state='confirmed'""")
    db.execute("DROP VIEW IF EXISTS visible_item")
    db.execute("""CREATE VIEW visible_item AS
        SELECT id,revision,1 AS version,'decision' AS type,title,source,body,kind,'{}' AS attributes
        FROM current_record WHERE state='confirmed'
        UNION ALL
        SELECT v.id,v.revision,v.version,v.kind,v.title,v.source,NULL,NULL,v.attributes
        FROM content_version v JOIN latest_assertion a USING(id,revision) WHERE a.state='confirmed'""")
    # Earlier readers join provenance directly by stable UUID. Expose only its current source.
    db.execute("ALTER TABLE submission_item RENAME TO submitted")
    db.execute("""CREATE VIEW submission_item AS
        SELECT i.batch_id,i.position,coalesce(v.id,i.subject) AS subject,i.version
        FROM submitted i LEFT JOIN content_version v ON v.evidence=i.subject
        WHERE v.id IS NULL OR EXISTS (SELECT 1 FROM latest_assertion l
            WHERE l.id=v.id AND l.revision=v.revision)""")
    db.execute("""CREATE TRIGGER insert_submission INSTEAD OF INSERT ON submission_item BEGIN
        INSERT INTO submitted VALUES(NEW.batch_id,NEW.position,NEW.subject,NEW.version); END""")


def stage(db, proposal, base):
    db.execute("""CREATE TRIGGER IF NOT EXISTS require_content_review BEFORE INSERT ON transition_log
                  BEGIN SELECT supports_content_review(); END""")
    db.execute("INSERT INTO content_change VALUES(?,?,?)", (proposal, base.subject, base.revision))


def lookup(db, proposal):
    keys = SQLiteKeyIndex(db)
    subject = keys.lookup(proposal.key)
    obj = keys.visible(subject) if subject else None
    if not obj:
        return None
    loc = obj.get("location")
    return Current(Base(subject, obj["revision"]), proposal.key, (loc["field"], loc["value"]) if loc else None)


def candidate(row, concepts):
    values = json.loads(row["attributes"])
    key = declaration(concepts[row["kind"]]).identify(values)
    return Proposal(row["title"], row["source"], values, key, Base(row["subject"], row["base"]))


QUERY = """SELECT p.*,f.kind,f.title,f.attributes,c.subject,c.base
           FROM content_change c JOIN latest_assertion p ON c.proposal=p.id
           JOIN fact f ON f.id=p.id WHERE p.state='proposed_change'"""


def pending(db, concepts):
    for row in db.execute(QUERY):
        proposal = candidate(row, concepts)
        current = SQLiteKeyIndex(db).visible(row["subject"])
        if current:
            yield dict(id=row["id"], revision=row["revision"], version=row["version"], type=row["kind"],
                       title=proposal.title, values=proposal.values, source=proposal.source,
                       base=dict(id=row["subject"], revision=row["base"]), current=current,
                       obsolete=not applicable(proposal, lookup(db, proposal)))


class SQLiteReview:
    def __init__(self, db, proposal_id, actor, timestamp):
        self.db, self.proposal_id = db, proposal_id
        self.actor, self.timestamp = actor, timestamp

    def current(self, proposal):
        return lookup(self.db, proposal)

    def record(self, updated):
        self.db.execute("INSERT INTO transition_log VALUES(?,2,?,?,?)",
                        (self.proposal_id, "applied" if updated else "dismissed", self.actor, self.timestamp))
        if updated:
            self.db.execute("INSERT INTO transition_log VALUES(?,?,'confirmed',?,?)",
                            (updated.subject, updated.revision, self.actor, self.timestamp))


def review(db, data, concepts, actor, timestamp):
    exact(data, "request_id version id revision state base")
    row = db.execute(QUERY + " AND p.id=?", (data["id"],)).fetchone()
    if not row or type(data["revision"]) is not int or data["revision"] != row["revision"]:
        raise Conflict()
    proposal = candidate(row, concepts)
    if Base.parse(data["base"], None) != proposal.base:
        raise Conflict()
    try:
        updated = batch_application.review(proposal, data["state"], SQLiteReview(db, row["id"], actor, timestamp))
    except Outdated as exc:
        raise Conflict() from exc
    if updated:
        return dict(id=updated.subject, revision=updated.revision, state="confirmed", proposal=row["id"])
    return dict(id=row["id"], revision=2, state="dismissed")


def history(db, subject):
    rows = db.execute("""SELECT v.*,p.actor AS proposed_by,p.changed AS proposed_at
                         FROM content_version v JOIN transition_log p ON p.id=v.evidence AND p.revision=1
                         WHERE v.id=? ORDER BY v.revision""", (subject,))
    for row in rows:
        item = dict(row)
        item["values"] = json.loads(item.pop("attributes"))
        yield item
