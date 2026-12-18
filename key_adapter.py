"""Catalog mapping and SQLite projection for confirmed keys."""
import json
import sqlite3

import key_application
from key_domain import Declaration, KeyConflict
from memory import Conflict
import locations

DDL = """
CREATE TABLE IF NOT EXISTS active_key(
    address TEXT PRIMARY KEY NOT NULL,
    subject TEXT NOT NULL UNIQUE REFERENCES fact(id)
);
"""


def enable_writer(db):
    # This marker belongs to this transaction's connection, not to the storage owner.
    db.create_function("supports_declared_keys", 0, lambda: 1)


def protect_format(db):
    # An older writer cannot maintain this projection. Its connection lacks the
    # marker and SQLite rejects the statement before any v2 effect can commit.
    for table in ("assertion", "transition_log", "catalog"):
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS require_keys_{table}
                    BEFORE INSERT ON {table} BEGIN
                    SELECT supports_declared_keys();
                    END""")


def declaration(definition):
    if "identity" not in definition:
        return None
    spec = definition["identity"]
    if not isinstance(spec, dict):
        raise ValueError("identity")
    expected = {"practice", "owner", "scope", "fields"}
    if spec.get("scope") == "repository":
        expected.add("repository_field")
    if "cardinality" in spec:
        expected.add("cardinality")
    if set(spec) != expected:
        raise ValueError("identity fields")
    required = {p["id"]: p["primitive"] for p in definition["properties"] if p["required"]}
    return Declaration.declare(definition["id"], spec["practice"], spec["owner"], spec["scope"],
                               spec.get("repository_field"), spec["fields"], required,
                               spec.get("cardinality", "many"))


def check_location(definition, name):
    contract = declaration(definition)
    if contract:
        try:
            contract.check_location(name)
        except KeyConflict as error:
            raise Conflict() from error


def address(key):
    # A sequence of typed pairs in declaration order. No delimiter parsing or case folding.
    return json.dumps([key.kind, key.repository, key.parts], ensure_ascii=False, separators=(",", ":"))


class SQLiteKeyIndex:
    def __init__(self, db):
        self.db = db

    def lookup(self, key):
        row = self.db.execute("SELECT subject FROM active_key WHERE address=?", (address(key),)).fetchone()
        return row["subject"] if row else None

    def claim(self, key, subject):
        try:
            self.db.execute("INSERT INTO active_key VALUES(?,?)", (address(key), subject))
        except sqlite3.IntegrityError as error:
            raise KeyConflict() from error

    def release(self, subject):
        self.db.execute("DELETE FROM active_key WHERE subject=?", (subject,))

    def visible(self, subject):
        row = self.db.execute("SELECT * FROM visible_item WHERE id=?", (subject,)).fetchone()
        return locations.project(self.db, row) if row else None


def on_review(db, concepts, subject, state):
    index = SQLiteKeyIndex(db)
    if state == "withdrawn":
        key_application.withdraw(index, subject)
    if state != "confirmed":
        return
    row = db.execute("SELECT kind,attributes FROM fact WHERE id=?", (subject,)).fetchone()
    if row:
        spec = declaration(concepts[row["kind"]])
        if spec:
            try:
                key_application.confirm(index, spec, subject, json.loads(row["attributes"]))
            except KeyConflict as error:
                raise Conflict() from error


def read_by_key(db, data, definition):
    spec = declaration(definition)
    if not spec:
        raise ValueError("no declared key")
    selector = "single" if spec.cardinality == "one" else "key"
    expected = {"type", selector}
    if spec.repository_field:
        expected.add("repository")
    if set(data) != expected or (selector == "single" and data["single"] is not True):
        raise ValueError("lookup fields")
    item = key_application.get(SQLiteKeyIndex(db), spec, data.get("key", {}), data.get("repository"))
    if item is not None:
        item["cardinality"] = spec.cardinality
        if "origin" in definition:
            item["origin"] = definition["origin"]
    return item
