"""Versioned knowledge in one project database, alongside the original decisions."""
import hashlib
import json
import re
from contextlib import closing
from uuid import uuid4

import find_adapter
import draft_adapter
from draft_domain import DraftConflict
import find_application
import around_adapter
import around_application
import locations
import key_adapter
import catalog_adapter
import batch_adapter
import revision_adapter
import reading_adapter
import reference_application
import reference_adapter
import withdrawal_adapter
from identity_domain import TimeCut
from memory import Conflict, TRANSITIONS, now
from vocabulary import INITIAL, PRIMITIVES, exact, field, index, validate_values


class Missing(Exception):
    """Missing and inaccessible resources have the same external representation."""


DDL = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS catalog(
    version INTEGER PRIMARY KEY, document TEXT NOT NULL, source TEXT NOT NULL, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS concept(
    version INTEGER REFERENCES catalog, name TEXT NOT NULL, PRIMARY KEY(version,name));
CREATE TABLE IF NOT EXISTS predicate(
    version INTEGER NOT NULL, name TEXT NOT NULL, src TEXT NOT NULL, dst TEXT NOT NULL,
    PRIMARY KEY(version,name), UNIQUE(version,name,src,dst),
    FOREIGN KEY(version,src) REFERENCES concept(version,name),
    FOREIGN KEY(version,dst) REFERENCES concept(version,name));
CREATE TABLE IF NOT EXISTS assertion(
    id TEXT PRIMARY KEY, version INTEGER NOT NULL REFERENCES catalog, source TEXT NOT NULL,
    UNIQUE(id,version));
CREATE TABLE IF NOT EXISTS transition_log(
    id TEXT REFERENCES assertion, revision INTEGER, state TEXT NOT NULL,
    actor TEXT NOT NULL, changed TEXT NOT NULL, PRIMARY KEY(id,revision));
CREATE VIEW IF NOT EXISTS latest_assertion AS
    SELECT a.*, t.revision,t.state,t.actor,t.changed FROM assertion a JOIN transition_log t USING(id)
    WHERE t.revision=(SELECT max(x.revision) FROM transition_log x WHERE x.id=a.id);
CREATE TABLE IF NOT EXISTS fact(
    id TEXT PRIMARY KEY, version INTEGER NOT NULL, kind TEXT NOT NULL CHECK(kind!='decision'),
    title TEXT NOT NULL, attributes TEXT NOT NULL,
    FOREIGN KEY(id,version) REFERENCES assertion(id,version),
    FOREIGN KEY(version,kind) REFERENCES concept(version,name));
CREATE TABLE IF NOT EXISTS receipt(
    actor TEXT NOT NULL, request_id TEXT NOT NULL, digest TEXT NOT NULL, operation TEXT NOT NULL,
    response TEXT NOT NULL, created TEXT NOT NULL, PRIMARY KEY(actor,request_id));
CREATE TABLE IF NOT EXISTS request_attempt(
    actor TEXT NOT NULL, request_id TEXT NOT NULL, received TEXT NOT NULL,
    replay INTEGER NOT NULL CHECK(replay IN (0,1)),
    FOREIGN KEY(actor,request_id) REFERENCES receipt(actor,request_id));
"""


def visible(db, key, valid_at=None, known_at=None):
    row = db.execute("SELECT * FROM visible_item WHERE id=?", (key,)).fetchone()
    obj = row and locations.project(db, row, valid_at, known_at)
    if not obj:
        raise Missing()
    return obj


def catalog(db, version=None):
    if version is None:
        row = db.execute("SELECT * FROM catalog ORDER BY version DESC LIMIT 1").fetchone()
    else:
        row = db.execute("SELECT * FROM catalog WHERE version=?", (version,)).fetchone()
    if not row:
        raise Missing()
    return dict(version=row["version"], source=row["source"], created=row["created"],
                capabilities={"primitives": list(PRIMITIVES), "rules": False, "locations": True, "declared_keys": True,
                              "type_profiles": True, "batches": True, "content_review": True,
                              "withdrawal_review": True, "derived_readings": True, "reading_references": True,
                              "around": True, "find": True},
                **json.loads(row["document"]))


def publish(db, version, definitions, source):
    db.execute("INSERT INTO catalog VALUES(?,?,?,?)",
               (version, json.dumps(definitions), source, now()))
    db.executemany("INSERT INTO concept VALUES(?,?)",
                   [(version, d["id"]) for d in definitions["concepts"]])
    db.executemany("INSERT INTO predicate VALUES(?,?,?,?)",
                   [(version, d["id"], d["origin"], d["target"]) for d in definitions["relations"]])
    return {"version": version}


def endpoint(db, ref):
    exact(ref, "id revision")
    current = visible(db, field(ref, "id", 36))
    if type(ref["revision"]) is not int or ref["revision"] != current["revision"]:
        raise Conflict()
    return current["id"], current["revision"], current["type"]


def propose(db, path, data, definitions):
    version = data["version"]
    key = str(uuid4())
    source = field(data, "source", 300)
    db.execute("INSERT INTO assertion VALUES(?,?,?)", (key, version, source))
    if path == "moves":
        concepts = index(definitions["concepts"])
        locations.propose_move(db, key, data, concepts)
        key_adapter.check_location(concepts[data["subject"]["type"]], data["field"])
    elif path == "items":
        kind = data["type"]
        exact(data, "request_id version type title values source" + (" location" if "location" in data else ""))
        if kind == "decision":
            raise ValueError("use v1")
        definition = index(definitions["concepts"])[kind]
        validate_values(definition, data["values"])
        spec = key_adapter.declaration(definition)
        if spec:
            spec.identify(data["values"])
        db.execute("INSERT INTO fact VALUES(?,?,?,?,?)",
                   (key, version, kind, field(data, "title", 140), json.dumps(data["values"])))
        if "location" in data:
            locations.initial(db, key, data["values"], data["location"])
            key_adapter.check_location(definition, data["location"]["field"])
    else:
        kind = data["type"]
        exact(data, "request_id version type origin target source")
        rel = index(definitions["relations"])[kind]
        src, dst = endpoint(db, data["origin"]), endpoint(db, data["target"])
        if src[2] != rel["origin"] or dst[2] != rel["target"]:
            raise ValueError("endpoint type")
        db.execute("INSERT INTO edge VALUES(?,?,?,?,?,?,?,?,?)", (key, version, kind, *src, *dst))
    return dict(id=key, revision=1, state="pending")


def review(db, data):
    exact(data, "request_id version id revision state")
    key = field(data, "id", 36)
    row = db.execute("SELECT * FROM latest_assertion WHERE id=?", (key,)).fetchone()
    if not row:
        raise Missing()
    if (type(data["revision"]) is not int or data["revision"] != row["revision"]
            or data["state"] not in TRANSITIONS.get(row["state"], ())):
        raise Conflict()
    if db.execute("SELECT 1 FROM reading_member WHERE subject=?", (key,)).fetchone():
        raise Conflict()
    if data["state"] == "confirmed":
        locations.check_review(db, key)
    link = db.execute("SELECT * FROM edge WHERE id=?", (key,)).fetchone()
    if link and data["state"] == "confirmed":
        for end in ("src", "dst"):
            endpoint(db, {"id": link[end], "revision": link[end + "_rev"]})
    return dict(id=key, revision=row["revision"] + 1, state=data["state"])


def links(db, key=None, valid_at=None, known_at=None):
    pending = key is None
    query = """SELECT a.*,e.name AS type,e.src,e.dst,e.src_rev,e.dst_rev
               FROM edge e JOIN latest_assertion a USING(id) WHERE a.state=?"""
    args = ("pending",) if pending else ("confirmed", key, key)
    if not pending:
        query += " AND (e.src=? OR e.dst=?)"
    for row in db.execute(query, args):
        if known_at and not TimeCut(valid_at, known_at).knows(locations.instant(row["changed"])):
            continue
        try:
            src = visible(db, row["src"], valid_at, known_at)
            dst = visible(db, row["dst"], valid_at, known_at)
        except Missing:
            continue
        if (row["src_rev"], row["dst_rev"]) != (src["revision"], dst["revision"]):
            continue
        result = dict(row)
        if pending:
            result.update(origin=src, target=dst)
        else:
            outgoing = key == row["src"]
            result.update(direction="out" if outgoing else "in", other=dst if outgoing else src)
        yield result


class Knowledge:
    def __init__(self, memory):
        self.memory = memory
        with closing(memory.connect()) as db, db:
            db.executescript(DDL + locations.DDL + key_adapter.DDL + batch_adapter.DDL + withdrawal_adapter.DDL + reading_adapter.DDL
                             + reference_adapter.DDL + draft_adapter.DDL)
            revision_adapter.install(db)
            if not db.execute("SELECT 1 FROM catalog").fetchone():
                publish(db, 1, INITIAL, "v1")

    def drafts(self, operation, data, reviewer):
        if operation != "drafts" and not reviewer:
            raise PermissionError()
        if data["project"] != self.memory.project:
            raise Missing()
        with closing(self.memory.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE" if operation in ("drafts", "drafts/review") else "BEGIN")
            store = draft_adapter.SQLiteDrafts(db, self.memory.project, now())
            try:
                result = draft_adapter.handle(store, operation, data)
            except DraftConflict:
                raise Conflict() from None
            if result is None:
                raise Missing()
            return result

    def find(self, data):
        with closing(self.memory.connect()) as db, db:
            db.execute("BEGIN")
            current = catalog(db)
            result = find_application.read(find_adapter.parse(data), find_adapter.SQLitePopulation(db),
                                           find_adapter.definitions(current))
            return dict(version=current["version"], query=data, **result)

    def get(self, data):
        with closing(self.memory.connect()) as db, db:
            db.execute("BEGIN")
            current = catalog(db)
            kind = field(data, "type", 48)
            definition = index(current["concepts"])[kind]
            item = key_adapter.read_by_key(db, data, definition)
            return dict(version=current["version"], item=item)

    def read(self, path, params, reviewer):
        with closing(self.memory.connect()) as db, db:
            db.execute("BEGIN")
            if path == "catalog" and params.keys() <= {"version"}:
                version = int(params["version"]) if params else None
                if version is not None and not 1 <= version <= 2**53 - 1:
                    raise ValueError("version")
                return catalog(db, version)
            if path == "around":
                current = catalog(db)
                view = around_adapter.SQLiteImpact(db, current, links)
                result = around_application.read(around_adapter.parse(params), view, current)
                if result is None:
                    raise Missing()
                return result
            if path == "references" and set(params) == {"id"}:
                result = reference_application.read(params["id"], reference_adapter.SQLiteReferences(db))
                if result is None:
                    raise Missing()
                return result
            if path == "readings" and not params:
                return dict(readings=reading_adapter.latest(db))
            if path == "sync":
                return reading_adapter.sync_status(db, params)
            if path == "items" and not params:
                rows = db.execute("SELECT * FROM visible_item ORDER BY title,id")
                return {"items": [obj for row in rows if (obj := locations.project(db, row))]}
            if path == "locations" and set(params) == {"id"}:
                key = params["id"]
                row = db.execute("SELECT * FROM visible_item WHERE id=?", (key,)).fetchone()
                history = locations.history(db, row) if row else None
                if history is None:
                    raise Missing()
                return {"id": key, "locations": history}
            if path == "items" and set(params) == {"id"}:
                key = params["id"]
                record = visible(db, key)
                if reviewer:
                    batch_adapter.add_provenance(db, record)
                response = {"item": record, "links": list(links(db, key))}
                if reviewer:
                    versions = list(revision_adapter.history(db, key))
                    if len(versions) > 1:
                        for item in versions:
                            batch_adapter.add_provenance(db, item, item["evidence"])
                        response["history"] = versions
                if "location" in record:
                    row = db.execute("SELECT * FROM visible_item WHERE id=?", (key,)).fetchone()
                    response["locations"] = locations.history(db, row)
                return response
            if path == "pending" and not params:
                if not reviewer:
                    raise PermissionError()
                rows = db.execute("""SELECT a.*,f.kind AS type,title,attributes,l.property,l.valid_from
                    FROM latest_assertion a JOIN fact f USING(id)
                    LEFT JOIN location l USING(id) WHERE state='pending' """)
                pending = []
                for row in rows:
                    obj = dict(row)
                    obj["values"] = json.loads(obj.pop("attributes"))
                    name, valid = obj.pop("property"), obj.pop("valid_from")
                    if name:
                        obj["location"] = dict(field=name, valid_from=valid)
                    batch_adapter.add_provenance(db, obj)
                    pending.append(obj)
                result = {"items": pending + list(links(db)), "moves": list(locations.pending(db))}
                concepts = index(catalog(db)["concepts"])
                readings = reading_adapter.latest(db)
                if readings:
                    result["readings"] = readings
                withdrawals = list(withdrawal_adapter.pending(db, concepts, links))
                if withdrawals:
                    for withdrawal in withdrawals:
                        batch_adapter.add_provenance(db, withdrawal)
                    result["withdrawals"] = withdrawals
                changes = list(revision_adapter.pending(db, concepts))
                if changes:
                    for change in changes:
                        batch_adapter.add_provenance(db, change)
                    result["changes"] = changes
                return result
            raise ValueError("route")

    def write(self, path, data, reviewer, *, producer_token=None):
        if path not in {"catalog", "items", "links", "moves", "review", "batches", "integrations"}:
            raise ValueError("route")
        if path in {"catalog", "review", "integrations"} and not reviewer:
            raise PermissionError()
        snapshot = path == "batches" and "snapshot" in data
        if producer_token is not None and (not snapshot or reviewer):
            raise PermissionError()
        actor = "local-reviewer" if reviewer else "client"
        request = data["request_id"]
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", request):
            raise ValueError("request")
        raw = json.dumps([path, data], sort_keys=True, ensure_ascii=False, allow_nan=False)
        digest = hashlib.sha256(raw.encode()).hexdigest()
        with closing(self.memory.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            key_adapter.enable_writer(db)
            db.create_function("supports_readings", 0, lambda: 1)
            db.create_function("supports_references", 0, lambda: 1)
            if snapshot:
                grant = reading_adapter.authorize(self.memory, producer_token, data)
                actor = "producer/" + grant[0].producer
            db.create_function("supports_withdrawal_review", 0, lambda: 1)
            db.create_function("supports_content_review", 0, lambda: 1)
            db.create_function("supports_batches", 0, lambda: 1)
            db.create_function("supports_type_profiles", 0, lambda: 1)
            prior = db.execute("SELECT * FROM receipt WHERE actor=? AND request_id=?",
                               (actor, request)).fetchone()
            if prior:
                if prior["digest"] != digest:
                    raise Conflict()
                if snapshot:
                    reading_adapter.verify(data, grant[1])
                db.execute("INSERT INTO request_attempt VALUES(?,?,?,1)", (actor, request, now()))
                result = json.loads(prior["response"])
                return dict(receipt=result, replayed=True) if path == "batches" else result
            current = catalog(db)
            version = data["version"]
            if type(version) is not int or version != current["version"]:
                raise Conflict()
            received = now()
            if snapshot:
                result = reading_adapter.submit(db, data, actor, current, received, grant)
            elif path == "integrations":
                result = reading_adapter.integration(db, data, actor, received)
            elif path == "batches":
                result = batch_adapter.submit(db, data, actor, current, received)
            elif path == "review" and "impact" in data:
                result = withdrawal_adapter.review(db, data, index(current["concepts"]), actor, received, links)
            elif path == "review" and "base" in data:
                result = revision_adapter.review(db, data, index(current["concepts"]), actor, received)
            elif path == "catalog":
                exact(data, "request_id version concepts relations source")
                base = {k: current[k] for k in ("concepts", "relations")}
                source = field(data, "source", 300)
                result = catalog_adapter.publish(db, base, data,
                                                 lambda definitions: publish(db, version + 1, definitions, source))
            else:
                result = review(db, data) if path == "review" else propose(db, path, data, current)
                if path == "review":
                    key_adapter.on_review(db, index(current["concepts"]), result["id"], result["state"])
                db.execute("INSERT INTO transition_log VALUES(?,?,?,?,?)",
                           (result["id"], result["revision"], result["state"], actor, now()))
            db.execute("INSERT INTO receipt VALUES(?,?,?,?,?,?)",
                       (actor, request, digest, path, json.dumps(result), received))
            db.execute("INSERT INTO request_attempt VALUES(?,?,?,0)", (actor, request, received))
            return dict(receipt=result, replayed=False) if path == "batches" else result
