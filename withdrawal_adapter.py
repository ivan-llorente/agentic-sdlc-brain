"""Reviewer-only withdrawal projections. Keep the evidence and exact endpoint."""
import hashlib
import json

import batch_application
import key_application
from batch_domain import Base, Outdated, Withdrawal, applicable
from key_adapter import SQLiteKeyIndex, declaration
from memory import Conflict
from revision_adapter import lookup
from vocabulary import exact


DDL = """
CREATE TABLE IF NOT EXISTS withdrawal(
    proposal TEXT PRIMARY KEY NOT NULL REFERENCES fact,
    subject TEXT NOT NULL REFERENCES fact, base INTEGER NOT NULL,
    reason TEXT NOT NULL, CHECK(subject<>proposal),
    FOREIGN KEY(subject,base) REFERENCES endpoint(id,revision));
CREATE TABLE IF NOT EXISTS withdrawal_review(
    proposal TEXT PRIMARY KEY NOT NULL REFERENCES withdrawal, impact TEXT NOT NULL);
"""


def stage(db, subject, proposal):
    db.execute("""CREATE TRIGGER IF NOT EXISTS require_withdrawal_review BEFORE INSERT ON transition_log
                  BEGIN SELECT supports_withdrawal_review(); END""")
    db.execute("INSERT INTO withdrawal VALUES(?,?,?,?)",
               (subject, proposal.base.subject, proposal.base.revision, proposal.reason))


QUERY = """SELECT p.*, f.kind, f.attributes, b.repository, w.subject, w.base, w.reason
           FROM withdrawal w JOIN latest_assertion p ON w.proposal=p.id
           JOIN fact f ON f.id=p.id JOIN submitted i ON i.subject=p.id
           JOIN submission b ON b.id=i.batch_id WHERE p.state='proposed_withdrawal'"""


def candidate(row, concepts):
    spec = declaration(concepts[row["kind"]])
    key = spec.resolve(json.loads(row["attributes"]), row["repository"])
    return Withdrawal(key, Base(row["subject"], row["base"]), row["reason"], row["source"])


def consequences(db, subject, links):
    current = SQLiteKeyIndex(db).visible(subject)
    cited = sorted(links(db, subject), key=lambda link: link["id"]) if current else []
    payload = json.dumps([current, cited], sort_keys=True, separators=(",", ":"))
    return current, cited, hashlib.sha256(payload.encode()).hexdigest()


def pending(db, concepts, links):
    for row in db.execute(QUERY):
        proposal = candidate(row, concepts)
        current, cited, impact = consequences(db, row["subject"], links)
        if current:
            selector = dict(key=dict(proposal.key.parts)) if proposal.key.parts else dict(single=True)
            yield dict(id=row["id"], revision=row["revision"], version=row["version"], type=row["kind"],
                       reason=proposal.reason, source=proposal.source, links=cited, impact=impact,
                       base=dict(id=row["subject"], revision=row["base"]), current=current,
                       obsolete=not applicable(proposal, lookup(db, proposal)), **selector)


class SQLiteWithdrawals:
    def __init__(self, db, proposal_id, actor, timestamp, links):
        self.db, self.proposal_id = db, proposal_id
        self.actor, self.timestamp, self.links = actor, timestamp, links

    def current(self, proposal):
        return lookup(self.db, proposal)

    def impact(self, subject):
        return consequences(self.db, subject, self.links)[2]

    def record(self, withdrawn, impact):
        self.db.execute("INSERT INTO withdrawal_review VALUES(?,?)", (self.proposal_id, impact))
        self.db.execute("INSERT INTO transition_log VALUES(?,2,?,?,?)",
                        (self.proposal_id, "applied" if withdrawn else "dismissed", self.actor, self.timestamp))
        if withdrawn:
            key_application.withdraw(SQLiteKeyIndex(self.db), withdrawn.subject)
            self.db.execute("INSERT INTO transition_log VALUES(?,?,'withdrawn',?,?)",
                            (withdrawn.subject, withdrawn.revision, self.actor, self.timestamp))


def review(db, data, concepts, actor, timestamp, links):
    exact(data, "request_id version id revision state base impact")
    row = db.execute(QUERY + " AND p.id=?", (data["id"],)).fetchone()
    if not row or type(data["revision"]) is not int or data["revision"] != row["revision"]:
        raise Conflict()
    proposal = candidate(row, concepts)
    if Base.parse(data["base"], None) != proposal.base or not isinstance(data["impact"], str):
        raise Conflict()
    try:
        port = SQLiteWithdrawals(db, row["id"], actor, timestamp, links)
        withdrawn = batch_application.review_withdrawal(proposal, data["state"], data["impact"], port)
    except Outdated as exc:
        raise Conflict() from exc
    if withdrawn:
        return dict(id=withdrawn.subject, revision=withdrawn.revision, state="withdrawn", proposal=row["id"])
    return dict(id=row["id"], revision=2, state="dismissed")
