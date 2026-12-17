"""Read-only, project-scoped context for the objects touched by one task."""
import hashlib
import json
from contextlib import closing

from knowledge import catalog, item, links
from memory import Conflict
from vocabulary import exact, field, index, validate_values


def resolve(db, selector, concepts):
    if not isinstance(selector, dict):
        raise ValueError("selector")
    if "id" in selector:
        exact(selector, "id")
        rows = db.execute("SELECT * FROM visible_item WHERE id=?", (field(selector, "id", 36),))
        wanted = {}
    else:
        if selector.keys() - {"type", "title", "values"}:
            raise ValueError("selector")
        kind = field(selector, "type", 48)
        definition = concepts[kind]
        wanted = selector.get("values", {})
        # A query may specify a subset of the fields required at creation.
        validate_values({"properties": [dict(p, required=False)
                                        for p in definition["properties"]]}, wanted)
        if "title" in selector:
            title = field(selector, "title", 140)
            rows = db.execute("SELECT * FROM visible_item WHERE type=? AND title=? ORDER BY id",
                              (kind, title))
        elif wanted:
            rows = db.execute("SELECT * FROM visible_item WHERE type=? ORDER BY id", (kind,))
        else:
            raise ValueError("empty selector")

    matches = []
    for row in rows:
        candidate = item(row)
        if all(candidate["values"].get(k) == v for k, v in wanted.items()):
            matches.append(candidate)
    if not matches:
        return {"status": "unresolved"}
    if len(matches) > 1:
        fields = ("id", "revision", "title", "type", "values", "source", "version")
        return {"status": "ambiguous", "candidates": [
            {k: m[k] for k in fields} for m in matches]}
    subject = matches[0]
    edges = sorted(links(db, subject["id"]), key=lambda edge: edge["id"])
    return {"status": "linked" if edges else "no_visible_links", "item": subject, "links": edges}


def context(memory, data, expected=None):
    """Prepare a fingerprint, then re-resolve before delivering any content."""
    exact(data, "subjects")
    subjects = data["subjects"]
    if not isinstance(subjects, list) or not 1 <= len(subjects) <= 16:
        raise ValueError("subjects")
    with closing(memory.connect()) as db, db:
        initial = db.execute("PRAGMA data_version").fetchone()[0]
        db.execute("BEGIN")
        current = catalog(db)
        concepts = index(current["concepts"])
        results = [resolve(db, s, concepts) for s in subjects]
        packet = dict(version=current["version"], results=results, depth=1)
        raw = json.dumps([memory.project, subjects, packet], sort_keys=True, ensure_ascii=False)
        stamp = hashlib.sha256(raw.encode()).hexdigest()
        db.commit()
        if db.execute("PRAGMA data_version").fetchone()[0] != initial:
            raise Conflict()
        if expected is None:
            return {"snapshot": stamp}
        if expected != stamp:
            raise Conflict()
        return dict(packet, snapshot=stamp)
