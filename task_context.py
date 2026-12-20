"""Read-only, project-scoped context for the objects touched by one task."""
import hashlib
import json
from contextlib import closing

import locations
from knowledge import catalog, links
from memory import Conflict
from vocabulary import exact, field, index, validate_values


def resolve(db, selector, concepts, valid_at=None, known_at=None):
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
        title = field(selector, "title", 140) if "title" in selector else None
        if title and not known_at:
            rows = db.execute("SELECT * FROM visible_item WHERE type=? AND title=? ORDER BY id",
                              (kind, title))
        elif title or wanted:
            rows = db.execute("SELECT * FROM visible_item WHERE type=? ORDER BY id", (kind,))
        else:
            raise ValueError("empty selector")

    matches = []
    for row in rows:
        candidate = locations.project(db, row, valid_at, known_at)
        if candidate and candidate["title"] == selector.get("title", candidate["title"]) and all(candidate["values"].get(k) == v for k, v in wanted.items()):
            matches.append(candidate)
    if not matches:
        return {"status": "unresolved"}
    if len(matches) > 1:
        fields = ("id", "revision", "title", "type", "values", "source", "version")
        return {"status": "ambiguous", "candidates": [
            {k: m[k] for k in fields} for m in matches]}
    subject = matches[0]
    if "id" not in selector and locations.uncertain(db, subject, valid_at, known_at):
        return {"status": "unresolved", "reason": "verify_location"}
    edges = sorted(links(db, subject["id"], valid_at, known_at), key=lambda edge: edge["id"])
    return {"status": "linked" if edges else "no_visible_links", "item": subject, "links": edges}


def context(memory, data, expected=None):
    """Prepare a fingerprint, then re-resolve before delivering any content."""
    if data.keys() - {"subjects", "valid_at", "known_at"}:
        raise ValueError("context")
    cut = {k: locations.instant(data[k]) for k in ("valid_at", "known_at") if k in data}
    subjects = data["subjects"]
    if not isinstance(subjects, list) or not 1 <= len(subjects) <= 16:
        raise ValueError("subjects")

    def resolve_all(db, current):
        concepts = index(current["concepts"])
        return [resolve(db, s, concepts, cut.get("valid_at"), cut.get("known_at")) for s in subjects]

    return snapshot(memory, subjects, expected, resolve_all, **cut)


def snapshot(memory, subjects, expected, resolve_all, **cut):
    """Fingerprint only the view resolved for this caller, in one transaction."""
    with closing(memory.connect()) as db, db:
        initial = db.execute("PRAGMA data_version").fetchone()[0]
        db.execute("BEGIN")
        current = catalog(db)
        results = resolve_all(db, current)
        packet = dict(version=current["version"], results=results, depth=1, **cut)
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
