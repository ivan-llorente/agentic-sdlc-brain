"""SQLite and wire-format adapters for identity. Connections are transaction scoped."""
from dataclasses import asdict

import identity_application as operations
from identity_domain import Basis, ContinuityConflict, Location, LocationHistory, Move, TimeCut, require_observed
import json
import re
from datetime import datetime, timezone

from memory import Conflict, now
from vocabulary import exact, field, validate_values

DDL = """
CREATE TABLE IF NOT EXISTS location(
    id TEXT PRIMARY KEY REFERENCES assertion,
    subject TEXT NOT NULL REFERENCES fact,
    previous TEXT REFERENCES assertion,
    subject_rev INTEGER,
    property TEXT NOT NULL, value TEXT NOT NULL, valid_from TEXT NOT NULL,
    CHECK((id=subject AND previous IS NULL AND subject_rev IS NULL)
       OR (id<>subject AND previous IS NOT NULL AND subject_rev IS NOT NULL)));
CREATE INDEX IF NOT EXISTS subject_locations ON location(subject);
"""


def instant(value):
    """Use one representation for comparisons, including existing review timestamps."""
    if not isinstance(value, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
            r"(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-5][0-9])", value):
        raise ValueError("timestamp")
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            raise ValueError("timezone required")
        return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")
    except OverflowError as error:
        raise ValueError("timestamp") from error


def initial(db, key, values, location):
    exact(location, "field valid_from")
    name = field(location, "field", 48)
    valid = instant(location["valid_from"])
    require_observed(valid, instant(now()))
    db.execute("INSERT INTO location VALUES(?,?,NULL,NULL,?,?,?)",
               (key, key, name, field(values, name, 500), valid))


def load_history(db, item_row):
    """A withdrawn claim invalidates the chain. Never fall back to a stale address."""
    rows = db.execute("""SELECT l.property,l.value,l.valid_from,l.subject_rev,a.source,t.*
        FROM location l JOIN assertion a USING(id) JOIN latest_assertion current USING(id)
        JOIN transition_log t ON t.id=l.id AND t.revision=2
        WHERE l.subject=? AND current.state IN ('confirmed','withdrawn') ORDER BY l.rowid""",
                      (item_row["id"],)).fetchall()
    if db.execute("""SELECT 1 FROM location JOIN latest_assertion USING(id)
                     WHERE subject=? AND state='withdrawn'""", (item_row["id"],)).fetchone():
        return LocationHistory(item_row["id"], (), withdrawn=True)
    result = []
    for row in rows:
        registered = instant(row["changed"])
        if not result and row["id"] != item_row["id"]:
            # A pre-extension item can be moved without rewriting its assertion.
            base = db.execute("""SELECT * FROM content_version WHERE id=? AND revision=?""",
                              (item_row["id"], row["subject_rev"])).fetchone()
            result.append(Location(id=base["id"], revision=base["revision"], field=row["property"],
                               value=json.loads(base["attributes"])[row["property"]], source=base["source"],
                               valid_from=None, recorded_at=instant(base["changed"]), actor=base["actor"]))
        result.append(Location(id=row["id"], revision=row["revision"], field=row["property"],
                           value=row["value"], valid_from=row["valid_from"], source=row["source"],
                           recorded_at=registered, actor=row["actor"]))
    return LocationHistory(item_row["id"], tuple(result))


def history(db, item_row):
    try:
        return [asdict(claim) for claim in load_history(db, item_row).known(TimeCut())]
    except ContinuityConflict:
        return None


def project(db, row, valid_at=None, known_at=None):
    obj = dict(row)
    obj["values"] = json.loads(obj.pop("attributes"))
    obj["state"] = "confirmed"
    cut = TimeCut(valid_at, known_at)
    if known_at:
        stamp = db.execute("""SELECT changed FROM latest_assertion WHERE id=?
                            UNION ALL SELECT changed FROM current_record WHERE id=?""",
                           (obj["id"], obj["id"])).fetchone()[0]
        if not cut.knows(instant(stamp)):
            # Only reached through a currently visible subject. Withdrawal wins over a time cut.
            older = db.execute("""SELECT * FROM content_version WHERE id=? AND revision<?
                                  ORDER BY revision DESC""", (obj["id"], obj["revision"]))
            version = next((v for v in older if cut.knows(instant(v["changed"]))), None)
            if version is None:
                return None
            obj.update(revision=version["revision"], version=version["version"], title=version["title"],
                       source=version["source"], values=json.loads(version["attributes"]))
    member = db.execute("SELECT reading_id FROM reading_member WHERE subject=? AND revision=?",
                        (obj["id"], obj["revision"])).fetchone()
    if member:
        obj["reading"] = member["reading_id"]
    try:
        current = load_history(db, row).resolve(cut)
    except ContinuityConflict:
        return None
    if current:
        obj["location"] = asdict(current)
        obj["values"][current.field] = current.value
    return obj


class SQLiteLocations:
    def __init__(self, db):
        self.db = db

    def occupants(self, kind, values):
        result = []
        for obj in visible_items(self.db, kind):
            if obj["values"] == values:
                last = Location(**obj["location"]) if "location" in obj else None
                basis = Basis(obj["id"], obj["revision"], last.id if last else obj["id"])
                result.append((basis, last))
        return result

    def stage(self, proposal, basis, move):
        self.db.execute("INSERT INTO location VALUES(?,?,?,?,?,?,?)",
                        (proposal, basis.subject, basis.previous, basis.revision,
                         move.field, move.destination, move.valid_from))


def visible_items(db, kind):
    for row in db.execute("SELECT * FROM visible_item WHERE type=? ORDER BY id", (kind,)):
        obj = project(db, row)
        if obj:
            yield obj


def propose_move(db, key, data, concepts):
    exact(data, "request_id version subject field destination valid_from source")
    subject = data["subject"]
    exact(subject, "type values")
    kind, values = subject["type"], subject["values"]
    validate_values(concepts[kind], values)
    name = field(data, "field", 48)
    destination = field(data, "destination", 500)
    valid = instant(data["valid_from"])
    field(values, name, 500)
    try:
        operations.propose(SQLiteLocations(db), key, Move(kind, values, name, destination, valid), instant(now()))
    except ContinuityConflict as error:
        raise Conflict() from error


def pending(db, key=None):
    query = """SELECT a.*,l.subject,l.previous,l.subject_rev,l.property AS field,
                l.value AS destination,l.valid_from FROM location l JOIN latest_assertion a USING(id)
                WHERE l.previous IS NOT NULL AND a.state='pending'"""
    if key is not None:
        query += " AND l.id=?"
    for row in db.execute(query, () if key is None else (key,)):
        visible = db.execute("SELECT * FROM visible_item WHERE id=?", (row["subject"],)).fetchone()
        obj = visible and project(db, visible)
        if obj:
            basis = Basis(obj["id"], row["subject_rev"], row["previous"])
            # Read the basis actually reviewed, even if a later revision removed the field.
            prior = db.execute("SELECT value FROM location WHERE id=? AND property=?",
                               (basis.previous, row["field"])).fetchone()
            if prior:
                original = prior["value"]
            else:
                version = db.execute("SELECT attributes FROM content_version WHERE id=? AND revision=?",
                                     (basis.subject, basis.revision)).fetchone()
                original = json.loads(version["attributes"])[row["field"]]
            obsolete = not basis.matches(obj["revision"], obj.get("location", obj)["id"])
            yield dict(row, subject=obj, original=original, obsolete=obsolete)


def check_review(db, key):
    initial_claim = db.execute("""SELECT f.kind,f.attributes FROM location l
        JOIN fact f ON f.id=l.subject WHERE l.id=? AND l.previous IS NULL""", (key,)).fetchone()
    if initial_claim:
        try:
            operations.verify_initial(SQLiteLocations(db), initial_claim["kind"],
                                      json.loads(initial_claim["attributes"]))
        except ContinuityConflict as error:
            raise Conflict() from error
        return
    if not db.execute("SELECT 1 FROM location WHERE id=? AND previous IS NOT NULL", (key,)).fetchone():
        return
    move = next(pending(db, key), None)
    if not move or move["obsolete"]:
        raise Conflict()
    obj = move["subject"]
    basis = Basis(obj["id"], move["subject_rev"], move["previous"])
    proposal = Move(obj["type"], obj["values"], move["field"], move["destination"], move["valid_from"])
    try:
        operations.verify_confirmation(SQLiteLocations(db), basis, proposal, instant(now()))
    except (ContinuityConflict, ValueError) as error:
        raise Conflict() from error


def uncertain(db, obj, valid_at, known_at):
    """An unreviewed candidate is never itself disclosed as evidence."""
    query = """SELECT p.changed,l.valid_from,r.changed AS reviewed
               FROM location l JOIN transition_log p ON p.id=l.id AND p.revision=1
               LEFT JOIN transition_log r ON r.id=l.id AND r.revision=2
               WHERE l.subject=? AND l.previous=? AND l.subject_rev=?"""
    for row in db.execute(query, (obj["id"], obj.get("location", obj)["id"], obj["revision"])):
        cut = TimeCut(valid_at, known_at)
        if cut.disputed(row["valid_from"], instant(row["changed"]),
                        instant(row["reviewed"]) if row["reviewed"] else None):
            return True
    return False
