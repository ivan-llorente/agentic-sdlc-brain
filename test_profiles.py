"""Publication, identity and reference contracts independent of domain-specific types."""
import ast
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import tempfile
import unittest

import catalog_application
from catalog_domain import Reference, TypeProfile
from key_domain import Declaration
from knowledge import Knowledge
from memory import Conflict, Memory
from test_keys import kind, uid


def single(name="inventory", scoped=True):
    entry = kind(name, [], scoped)
    entry["identity"]["cardinality"] = "one"
    return dict(entry, origin="derived")


def reference(field="calls", targets=("endpoint",), cardinality="one", by="name"):
    return dict(field=field, targets=list(targets), cardinality=cardinality, by=by)


class ProfileRules(unittest.TestCase):
    def test_domain_and_use_case_do_not_import_infrastructure(self):
        for name in ("catalog_application", "catalog_domain"):
            tree = ast.parse(Path(__file__).with_name(name + ".py").read_text())
            allowed = {"typing", "dataclasses", "re", "key_domain", "catalog_domain"}
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    self.assertTrue(all(item.name in allowed for item in node.names))
                if isinstance(node, ast.ImportFrom):
                    self.assertIn(node.module, allowed)

    def test_atomic_publication_port(self):
        class Fake:
            writes = 0

            def commit(self):
                self.writes += 1
                return {"version": 2}

        ref = Reference("contains", ("test",), "many", "key")
        key = Declaration.declare("plan", "planning", "team", "organization", None, [], {}, "one")
        plan = TypeProfile(key, "reported", None, (ref,), frozenset(), frozenset())
        writer = Fake()
        with self.assertRaises(ValueError):
            catalog_application.publish({}, {"plan": plan}, writer)
        self.assertEqual(writer.writes, 0)
        test = Declaration.declare("test", "planning", "team", "organization", None, [], {}, "one")
        target = TypeProfile(test, "reported", None, (), frozenset(), frozenset())
        catalog_application.publish({}, {"plan": plan, "test": target}, writer)
        self.assertEqual(writer.writes, 1)


class ProfileTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.memory = Memory(Path(tmp.name) / "db", "lab")
        self.store = Knowledge(self.memory)
        self.route = dict(kind("route", ["method", "pattern"], True), names="pattern",
                          origin="reported", references=[reference()])
        self.endpoint = dict(kind("endpoint", ["name"], True), names="name", origin="derived")
        self.study = dict(kind("study", ["code"]), origin="accepted", names="code")
        self.scenario = dict(kind("scenario", ["name"], True),
                             references=[reference("steps", ["route", "endpoint"], "many", "name")])
        self.version = 1

    def send(self, operation, **data):
        return self.store.write(operation, dict(request_id=uid(), version=self.version, **data),
                                operation in ("catalog", "review"))

    def publish(self, *entries, relations=None):
        answer = self.send("catalog", concepts=list(entries), relations=relations or [], source="Profile")
        self.version = answer["version"]

    def add(self, name, **values):
        return self.send("items", type=name, title=name, source="Source", values=values)

    def review(self, row, state="confirmed"):
        return self.send("review", id=row["id"], revision=row["revision"], state=state)

    def catalog(self, **params):
        return self.store.read("catalog", params, False)

    def test_scope_and_explicit_selector(self):
        self.publish(single(), single("overview", False), self.study)
        for group in ("first", "second"):
            confirmed = self.review(self.add("inventory", repo=group))
            item = self.store.get(dict(type="inventory", single=True, repository=group))["item"]
            self.assertEqual(item["id"], confirmed["id"])
            self.assertEqual((item["origin"], item["cardinality"], item["key"]), ("derived", "one", {}))
        self.review(self.add("overview"))
        with self.assertRaises(Conflict):
            self.review(self.add("overview"))
        self.assertIsNotNone(self.store.get(dict(type="overview", single=True))["item"])
        for request in [dict(type="overview", key={}), dict(type="overview", single=1),
                        dict(type="inventory", single=True), dict(type="overview", single=True, key={}),
                        dict(type="study", single=True), dict(type="study", key={})]:
            with self.assertRaises(ValueError):
                self.store.get(request)

    def test_concurrent_confirmation_and_release(self):
        self.publish(single())
        a, b = [self.add("inventory", repo="same") for _ in range(2)]
        def confirm(row):
            try:
                return self.review(row)
            except Conflict:
                return None
        with ThreadPoolExecutor(2) as pool:
            winner, = [v for v in pool.map(confirm, (a, b)) if v]
        loser = a if winner["id"] == b["id"] else b
        query = dict(type="inventory", single=True, repository="same")
        self.assertEqual(self.store.get(query)["item"]["id"], winner["id"])
        self.review(winner, "withdrawn")
        self.assertIsNone(self.store.get(query)["item"])
        self.review(loser)
        self.assertEqual(self.store.get(query)["item"]["id"], loser["id"])

    def test_forward_and_self_references_do_not_create_links(self):
        self.publish(self.scenario, self.route, self.endpoint, self.study)
        catalog = self.catalog()
        self.assertTrue(catalog["capabilities"]["type_profiles"])
        self.assertFalse(catalog["capabilities"]["rules"])
        self.assertEqual(catalog["concepts"][1:3], [self.scenario, self.route])
        row = self.review(self.add("route", repo="a", method="GET", pattern="/x"))
        self.assertEqual(self.store.read("items", {"id": row["id"]}, False)["links"], [])
        with self.assertRaises(ValueError):
            self.add("route", repo="a", method="POST", pattern="/x", calls="Endpoint")
        self.publish(dict(self.study, references=[reference("related", ["study"], "many", "key")]))
        self.assertEqual(self.catalog(version=2)["concepts"][-1], self.study)

    def test_invalid_profiles_rollback(self):
        spec = single()["identity"]
        for invalid in [dict(single(), origin="trusted"), dict(single(), origin=None),
                        dict(single(), identity=dict(spec, cardinality="many")),
                        dict(single(), identity=dict(spec, cardinality=False)),
                        dict(self.study, identity=dict(self.study["identity"], cardinality="one")),
                        dict(self.study, names="unknown"), dict(self.study, names=None),
                        dict(self.study, references=[reference()]),
                        dict(self.endpoint, names="repo"), dict(self.endpoint, references="calls")]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.publish(single("other"), invalid)
        self.assertEqual(self.catalog()["version"], 1)

    def test_ill_formed_or_missing_targets(self):
        for bad in [reference(targets=["missing"]), reference(targets=[]), reference(targets=["endpoint"] * 2),
                    reference("pattern"), reference("not valid"), reference(by="title"),
                    reference(cardinality="some"), dict(reference(), url="https://invalid.invalid")]:
            with self.assertRaises(ValueError):
                self.publish(self.endpoint, dict(self.route, references=[bad]))
        with self.assertRaises(ValueError):
            self.publish(self.endpoint, dict(self.route, references=[reference(), reference()]))
        with self.assertRaises(ValueError):
            self.publish(self.route, kind("endpoint", ["name"], True))
        self.assertEqual(len(self.catalog()["concepts"]), 1)

    def test_versioned_compatibility_and_old_receipt(self):
        legacy = kind("legacy", ["name"])
        self.publish(self.route, self.endpoint, self.study, legacy)
        row = self.review(self.add("study", code="x"))
        previous = self.catalog()
        optional = dict(id="note", label="Note", primitive="string", required=False)
        request = dict(request_id=uid(), version=2, source="Next", relations=[],
                       concepts=[dict(self.study, properties=self.study["properties"] + [optional])])
        receipt = self.store.write("catalog", request, True)
        self.version = 3
        self.assertEqual(self.catalog(version=2), previous)
        self.assertEqual(self.store.get(dict(type="study", key={"code": "x"}))["item"]["id"], row["id"])
        for invalid in [dict(self.route, origin="derived"), dict(self.route, names="method"),
                        dict(self.route, references=[]), dict(self.route, references=[reference(cardinality="many")]),
                        dict(self.route, identity=dict(self.route["identity"], owner="New")),
                        dict(self.route, identity=dict(self.route["identity"], fields=["pattern"])),
                        dict(legacy, origin="derived"), dict(single("legacy", False), properties=legacy["properties"])]:
            with self.assertRaises(Conflict):
                self.publish(single("unrelated"), invalid)
        self.assertEqual(self.store.write("catalog", request, True), receipt)
        self.assertEqual(self.catalog()["version"], 3)
        with closing(self.memory.connect()) as db:
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_origin_does_not_activate_rules_or_allow_publication(self):
        self.publish(dict(self.study, origin="norm"))
        self.assertFalse(self.catalog()["capabilities"]["rules"])
        with self.assertRaises(PermissionError):
            self.store.write("catalog", {}, False)
        candidate = self.add("study", code="x")
        query = dict(type="study", key=dict(code="x"))
        self.assertIsNone(self.store.get(query)["item"])
        self.review(candidate)
        self.assertEqual(self.store.get(query)["item"]["origin"], "norm")
        self.assertFalse(self.catalog()["capabilities"]["rules"])

    def test_explicit_default_preserves_older_identity_encoding(self):
        old = kind("legacy", ["code"])
        self.publish(old)
        row = self.review(self.add("legacy", code="A"))
        explicit = dict(old, identity=dict(old["identity"], cardinality="many"))
        with self.assertRaises(ValueError):
            self.publish(explicit)
        note = dict(id="note", label="Note", primitive="string", required=False)
        self.publish(dict(explicit, properties=old["properties"] + [note]), single())
        current = self.catalog()["concepts"][1]
        self.assertEqual(current["identity"], old["identity"])
        self.assertEqual(current["properties"][-1], note)
        self.assertEqual(self.store.get(dict(type="legacy", key={"code": "A"}))["item"]["id"], row["id"])

    def test_only_append_optional_reference_fields(self):
        self.publish(self.endpoint, self.route, self.scenario)
        first = self.scenario["references"][0]
        second = reference("start", ["route"], "one", "key")
        extended = dict(self.scenario, references=[first, second])
        self.publish(extended)
        for refs in [[second, first], [dict(first, targets=["endpoint", "route"]), second]]:
            with self.assertRaises(Conflict):
                self.publish(dict(extended, references=refs))
        self.assertEqual(self.catalog()["concepts"][-1], extended)
