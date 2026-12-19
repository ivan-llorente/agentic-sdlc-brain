"""Decode the strict read contract and project visible revisions in SQLite."""
from catalog_adapter import profile
from find_domain import About, Condition, Kind, Query
from key_domain import Component
from locations import project
from reference_adapter import SQLiteReferences


def definitions(catalog):
    return {entry["id"]: Kind(profile(entry), {p["id"]: Component(p["id"], p["primitive"])
                                              for p in entry["properties"]}) for entry in catalog["concepts"]}


def selection(value):
    if not isinstance(value, list) or not value or not all(isinstance(s, str) for s in value):
        raise ValueError("invalid selection")
    return tuple(value)


def parse(data):
    if not isinstance(data, dict) or not {"types"} <= data.keys() <= {"types", "repositories", "where", "about", "limit"}:
        raise ValueError("invalid query")
    types = selection(data["types"])
    repos = selection(data["repositories"]) if "repositories" in data else ()
    where = data.get("where", [])
    if not isinstance(where, list):
        raise ValueError("conditions")
    conditions = []
    for entry in where:
        if not isinstance(entry, dict) or len(entry) != 2 or not isinstance(entry.get("field"), str):
            raise ValueError("invalid condition")
        op, = entry.keys() - {"field"}
        conditions.append(Condition(entry["field"], op, entry[op]))
    about = None
    if "about" in data:
        raw = data["about"]
        if (not isinstance(raw, dict) or not {"type"} <= raw.keys() <= {"type", "literal", "or_none", "none"}
                or not isinstance(raw["type"], str) or "literal" in raw and not isinstance(raw["literal"], dict)):
            raise ValueError("invalid about")
        about = About(raw["type"], raw.get("literal"), raw.get("or_none", False), raw.get("none", False))
    return Query(types, repos, tuple(conditions), about, data.get("limit", 20))


class SQLitePopulation:
    def __init__(self, db):
        self.db = db

    def visible(self, types):
        if not types:
            return
        placeholders = ",".join("?" for _ in types)
        rows = self.db.execute(f"SELECT * FROM visible_item WHERE type IN ({placeholders}) ORDER BY id", tuple(types))
        references = SQLiteReferences(self.db)
        for row in rows:
            item = project(self.db, row)
            if item is not None:
                if "reading" in item:
                    item = references.source(item["id"])
                yield item
