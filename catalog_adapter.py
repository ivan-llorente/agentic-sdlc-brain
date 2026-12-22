"""Translate the versioned JSON catalog and commit on the caller's SQLite transaction."""
import catalog_application
from catalog_domain import Reference, TypeProfile
from key_adapter import declaration, protect_format
from key_domain import KeyConflict
from memory import Conflict
from vocabulary import exact, extend


def profile(entry):
    for name in ("origin", "names"):
        if name in entry and not isinstance(entry[name], str):
            raise ValueError(name)
    refs = entry.get("references", [])
    if not isinstance(refs, list):
        raise ValueError("references")
    parsed = []
    for ref in refs:
        exact(ref, "field targets cardinality by" + (" within" if "within" in ref else ""))
        if "within" in ref and (not isinstance(ref["within"], list) or not ref["within"]):
            raise ValueError("within")
        if not isinstance(ref["targets"], list):
            raise ValueError("targets")
        parsed.append(Reference(ref["field"], tuple(ref["targets"]), ref["cardinality"], ref["by"],
                                tuple(ref.get("within", []))))
    properties = frozenset(p["id"] for p in entry["properties"])
    required_text = frozenset(p["id"] for p in entry["properties"] if p["required"] and p["primitive"] == "string")
    return TypeProfile(declaration(entry), entry.get("origin"), entry.get("names"), tuple(parsed),
                       properties, required_text)


class SQLitePublication:
    def __init__(self, db, base, definitions, save):
        self.base = base
        self.db = db
        self.definitions = definitions
        self.save = save

    def commit(self):
        # Domain compatibility has already been checked. Keep each existing
        # identity's wire representation: older readers reject even an explicit
        # default cardinality on a type that they could previously address.
        identities = {c["id"]: c["identity"] for c in self.base["concepts"] if "identity" in c}
        concepts = [dict(c, identity=identities[c["id"]]) if c["id"] in identities else c
                    for c in self.definitions["concepts"]]
        definitions = dict(self.definitions, concepts=concepts)
        if definitions == self.base:
            raise ValueError("empty change")
        if any("identity" in c for c in concepts):
            protect_format(self.db)
        if any({"origin", "names", "references"}.intersection(c)
               or "cardinality" in c.get("identity", {}) for c in concepts):
            # Reject older v2 writers, including those that understand keys only.
            for table in ("assertion", "transition_log", "catalog"):
                self.db.execute(f"""CREATE TRIGGER IF NOT EXISTS require_profiles_{table}
                                BEFORE INSERT ON {table} BEGIN
                                SELECT supports_type_profiles();
                                END""")
        return self.save(definitions)


def publish(db, base, changes, save):
    updated = extend(base, changes)
    previous = {c["id"]: profile(c) for c in base["concepts"]}
    candidate = {c["id"]: profile(c) for c in updated["concepts"]}
    try:
        return catalog_application.publish(previous, candidate, SQLitePublication(db, base, updated, save))
    except KeyConflict as error:
        raise Conflict() from error
