"""Declared identifiers, visibility and concurrency in the local catalog."""
import ast
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from uuid import uuid4

import key_application
from key_domain import Declaration, KeyConflict
from knowledge import Knowledge, Missing
from memory import Conflict, Memory


def uid():
    return uuid4().hex


def kind(name, keys, scoped=False):
    properties = [dict(id=k, label=k, primitive="string", required=True)
                  for k in keys + (["repo"] if scoped else [])]
    spec = dict(owner="Product", practice="writing", fields=keys, scope="organization")
    if scoped:
        spec.update(owner="Platform", practice="interfaces", scope="repository", repository_field="repo")
    return dict(id=name, label=name, description="Example", properties=properties, identity=spec)


class DomainTest(unittest.TestCase):
    def test_components_are_exact_and_ordered(self):
        spec = Declaration.declare("example", "terms", "product", "organization", None,
                                   ["enabled", "number"], {"enabled": "boolean", "number": "integer"})
        key = spec.resolve(dict(number=0, enabled=False), None)
        self.assertEqual(key.parts, (("enabled", False), ("number", 0)))
        for invalid in [dict(enabled=0, number=0), dict(enabled=True, number=1.0),
                        dict(enabled=False, number=False), dict(enabled=True, number=2**53)]:
            with self.assertRaises(ValueError):
                spec.resolve(invalid, None)

    def test_port_rechecks_read_permission(self):
        class Fake:
            value = None
            def lookup(self, key):
                return self.value
            def claim(self, key, subject):
                self.value = subject
            def visible(self, subject):
                return None
            def release(self, subject):
                self.value = None

        store = Fake()
        spec = Declaration.declare("entry", "glossary", "UX", "organization", None,
                                   ["code"], {"code": "string"})
        key = {"code": "draft"}
        key_application.confirm(store, spec, "one", key)
        self.assertIsNone(key_application.get(store, spec, key, None))
        with self.assertRaises(KeyConflict):
            key_application.confirm(store, spec, "two", key)
        key_application.withdraw(store, "one")
        self.assertIsNone(store.value)

    def test_no_outward_dependencies(self):
        for module, allowed in [("key_domain", {"typing", "dataclasses"}),
                                ("key_application", {"key_domain", "typing"})]:
            tree = ast.parse(Path(__file__).with_name(module + ".py").read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    self.assertTrue({n.name for n in node.names} <= allowed)
                if isinstance(node, ast.ImportFrom):
                    self.assertIn(node.module, allowed)


class DeclaredKeysTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.memory = Memory(Path(tmp.name) / "db", "lab")
        self.store = Knowledge(self.memory)
        self.route = kind("route", ["method", "pattern"], scoped=True)
        self.term = kind("term", ["code"])
        self.version = 1
        self.publish(self.route, self.term)
        self.key = {"method": "GET", "pattern": "/drafts"}

    def publish(self, *definitions):
        request = dict(version=self.version, request_id=uid(), source="manual",
                       concepts=list(definitions), relations=[])
        self.version = self.store.write("catalog", request, True)["version"]

    def add(self, values, name="route", **kwargs):
        return self.store.write("items", dict(version=self.version, request_id=uid(), title="same",
                                               type=name, source="doc1", values=values, **kwargs), False)

    def review(self, row, state="confirmed", request=None):
        request = dict(id=row["id"], revision=row["revision"], request_id=request or uid(),
                       version=self.version, state=state)
        return self.store.write("review", request, True)

    def fetch(self, parts, repo="first"):
        return self.store.get(dict(type="route", key=parts, repository=repo))["item"]

    def test_isolated_scopes_and_component_boundaries(self):
        for method, pattern, repo in [("GET", "/drafts", "first"), ("POST", "/drafts", "first"),
                                      ("GET", "/drafts", "second"), ("GET", "/Drafts", "first"),
                                      ("x|y", "z", "first"), ("x", "y|z", "first")]:
            parts = dict(pattern=pattern, method=method)
            self.review(self.add(dict(parts, repo=repo)))
        self.store = Knowledge(self.memory)
        records = [self.fetch(self.key), self.fetch(self.key, "second"),
                   self.fetch({"pattern": "/drafts", "method": "POST"}),
                   self.fetch(dict(self.key, pattern="/Drafts")),
                   self.fetch(dict(method="x|y", pattern="z")), self.fetch(dict(method="x", pattern="y|z"))]
        self.assertEqual(len({r["id"] for r in records}), 6)
        self.assertTrue(all(r["owner"] == "Platform" and r["source"] == "doc1" and r["revision"] == 2
                            for r in records))
        self.assertIsNone(self.fetch(self.key, "absent"))

    def test_malformed_and_wrong_scope(self):
        base = dict(type="route", key=self.key, repository="first")
        for bad in [dict(key={}), dict(key={"method": "GET"}), dict(key=dict(self.key, method=3)),
                    dict(key=dict(self.key, unknown=3)), dict(repository=" "), dict(repository=None),
                    dict(type="term", key=dict(code="x")), dict(type="unknown")]:
            with self.assertRaises((ValueError, KeyError)):
                self.store.get({**base, **bad})
        with self.assertRaises(ValueError):
            self.store.get(dict(type="route", key=self.key))

    def test_pending_withdrawal_and_old_receipts(self):
        proposed = self.add(dict(code="draft"), "term")
        request = dict(type="term", key=dict(code="draft"))
        self.assertIsNone(self.store.get(request)["item"])
        receipt = uid()
        row = self.review(proposed, request=receipt)
        self.assertEqual(self.review(proposed, request=receipt), row)
        self.assertEqual(self.store.get(request)["item"]["id"], row["id"])
        self.review(row, "withdrawn")
        self.assertEqual(self.review(proposed, request=receipt), row)
        self.assertIsNone(self.store.get(request)["item"])
        with self.assertRaises(Missing):
            self.store.read("items", {"id": row["id"]}, False)

    def test_concurrent_confirmation_is_atomic(self):
        proposals = [self.add(dict(self.key, repo="first")) for _ in range(2)]

        def review(row):
            try:
                return self.review(row)
            except Conflict:
                return None

        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(review, proposals))
        winner, = [r for r in outcomes if r]
        self.assertEqual(self.fetch(self.key)["id"], winner["id"])
        loser, = self.store.read("pending", {}, True)["items"]
        self.assertNotEqual(winner["id"], loser["id"])
        with closing(self.memory.connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM active_key").fetchone()[0], 1)
        self.review(loser, "dismissed")

    def test_reject_incompatible_declaration_or_takeover(self):
        self.review(self.add(dict(self.key, repo="first")))
        spec = self.route["identity"]
        for invalid in [dict(fields=["method"]), dict(fields=["pattern", "method"]),
                        dict(owner="Other"), dict(practice="Other")]:
            with self.assertRaises(Conflict):
                self.publish(kind("temporary", ["name"]), dict(self.route, identity={**spec, **invalid}))
        with self.assertRaises(Conflict):
            self.publish({k: v for k, v in self.route.items() if k != "identity"})
        self.assertEqual(self.store.read("catalog", {}, True)["version"], 2)
        with self.assertRaises(PermissionError):
            self.store.write("catalog", {}, False)
        optional = dict(id="note", label="Note", primitive="string", required=False)
        self.publish(dict(self.route, properties=self.route["properties"] + [optional]))
        self.assertEqual(self.version, 3)
        self.assertEqual(self.fetch(self.key)["version"], 2)
        with self.assertRaises(ValueError):
            self.publish(dict(self.route, properties=self.route["properties"] + [optional],
                              identity=dict(spec, fields=["note"])))

    def test_legacy_and_move_boundaries(self):
        legacy = kind("legacy", ["code"])
        legacy.pop("identity")
        self.publish(legacy)
        obj = self.review(self.add(dict(code="draft"), "legacy"))
        with self.assertRaises(Conflict):
            self.publish(kind("legacy", ["code"]))
        self.assertEqual(self.store.read("items", {"id": obj["id"]}, False)["item"]["id"], obj["id"])
        when = "2024-01-01T00:00:00Z"
        values = dict(self.key, repo="first")
        for field in ("repo", "pattern"):
            with self.assertRaises(Conflict):
                self.add(values, location=dict(field=field, valid_from=when))
        self.review(self.add(values))
        move = dict(version=self.version, request_id=uid(), source="demo",
                    subject=dict(type="route", values=values), field="pattern",
                    destination="/other", valid_from=when)
        with self.assertRaises(Conflict):
            self.store.write("moves", move, False)
        self.assertFalse(self.store.read("pending", {}, True)["moves"])
        self.assertEqual(self.fetch(self.key)["key"], self.key)

    def test_malformed_declaration(self):
        for invalid in [dict(fields=[]), dict(fields=["code", "code"]), dict(fields=["missing"]),
                        dict(scope="repository"), dict(scope="unsupported"), dict(owner=" "),
                        dict(repository_field="code"), dict(fields="code"), dict(practice=False)]:
            with self.assertRaises(ValueError):
                self.publish(dict(self.term, identity={**self.term["identity"], **invalid}))

    def test_older_connection_can_read_but_cannot_bypass_key_checks(self):
        proposal = self.add(dict(code="A"), "term")
        with closing(sqlite3.connect(self.memory.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM fact").fetchone()[0], 1)
            for sql, params in [
                ("INSERT INTO assertion VALUES(?,2,'old')", (uid(),)),
                ("INSERT INTO transition_log VALUES(?,2,'confirmed','old','time')", (proposal["id"],)),
                ("INSERT INTO catalog VALUES(3,'{}','old','time')", ()),
            ]:
                with self.assertRaisesRegex(sqlite3.OperationalError, "supports_declared_keys"), db:
                    db.execute(sql, params)
        self.store = Knowledge(self.memory)
        self.review(proposal)
        with self.assertRaises(Conflict):
            self.review(self.add(dict(code="A"), "term"))
        result = self.store.get(dict(type="term", key=dict(code="A")))
        self.assertEqual(result["item"]["id"], proposal["id"])
