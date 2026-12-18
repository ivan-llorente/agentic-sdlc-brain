"""Declarative catalog. Only server-generated schemas reach the validator."""

from jsonschema import Draft202012Validator

from catalog_domain import IDENTIFIER as KEY
from memory import Conflict, field as legacy_field

LIMIT = 2**53 - 1
PRIMITIVES = {
    "string": {"type": "string", "minLength": 1, "maxLength": 500},
    "integer": {"type": "integer", "minimum": -LIMIT, "maximum": LIMIT},
    "boolean": {"type": "boolean"},
}
INITIAL = {
    "concepts": [{"id": "decision", "label": "Decisión", "description": "Registro de v1",
                  "properties": []}],
    "relations": [],
}


def field(obj, key, limit):
    value = legacy_field(obj, key, limit)
    if len(value) > limit:
        raise ValueError(key)
    return value


def exact(obj, names):
    if not isinstance(obj, dict) or set(obj) != set(names.split()):
        raise ValueError("fields")


def index(entries, limit=128):
    if not isinstance(entries, list) or len(entries) > limit:
        raise ValueError("definitions")
    result = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("definition")
        key = entry["id"]
        if not KEY.fullmatch(key) or key in result:
            raise ValueError("identifier")
        field(entry, "label", 80)
        result[key] = entry
    return result


def concept(entry, old):
    optional = {"identity", "origin", "names", "references"}
    exact(entry, "id label description properties " + " ".join(optional.intersection(entry)))
    props = index(entry["properties"], 32)
    previous = index(old["properties"]) if old else {}
    if previous.keys() - props.keys():
        raise Conflict()
    for key, prop in props.items():
        exact(prop, "id label primitive required")
        if prop["primitive"] not in PRIMITIVES or type(prop["required"]) is not bool:
            raise ValueError("primitive")
        prior = previous.get(key)
        if prior and any(prior[k] != prop[k] for k in ("primitive", "required")):
            raise Conflict()
        if old and not prior and prop["required"]:
            raise Conflict()


def extend(current, changes):
    types, relations = index(current["concepts"]), index(current["relations"])
    for group, definitions in (("concepts", types), ("relations", relations)):
        for key, entry in index(changes[group]).items():
            old = definitions.get(key)
            field(entry, "description", 300)
            if key == "decision" or (old and old["description"] != entry["description"]):
                raise Conflict()
            if group == "concepts":
                concept(entry, old)
            else:
                exact(entry, "id label inverse description origin target")
                field(entry, "inverse", 80)
                for end in ("origin", "target"):
                    if entry[end] not in types:
                        raise ValueError("endpoint")
                    if old and entry[end] != old[end]:
                        raise Conflict()
            definitions[key] = entry
    result = {"concepts": list(types.values()), "relations": list(relations.values())}
    if result == current or max(len(types), len(relations)) > 128:
        raise ValueError("empty or oversized change")
    return result


def validate_values(definition, values):
    props = definition["properties"]
    schema = {"type": "object", "additionalProperties": False,
              "properties": {p["id"]: PRIMITIVES[p["primitive"]] for p in props},
              "required": [p["id"] for p in props if p["required"]]}
    if not Draft202012Validator(schema).is_valid(values):
        raise ValueError("attributes")
    for value in values.values():
        if isinstance(value, float) or isinstance(value, str) and (not value.strip() or "\0" in value):
            raise ValueError("attributes")
