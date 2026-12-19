"""Contract tests for derived evidence and two independent marks."""
import hashlib
import json
from pathlib import Path
import secrets


import ast
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import sqlite3
import tempfile
import unittest

from batch_domain import Origin, Rejection
from key_domain import Declaration
from knowledge import Knowledge, Missing
from memory import Conflict, Memory
from reading_application import submit
from reading_domain import Coverage, Integration, ReadingConflict, Scope, advance
from test_keys import kind, uid


def grant(data_path, project, body, token=None):
    token = token or secrets.token_urlsafe(32)
    digest = hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False, allow_nan=False,
                                       separators=(",", ":")).encode()).hexdigest()
    rule = dict(token_sha256=hashlib.sha256(token.encode()).hexdigest(), producer=body["producer"],
                type=body["snapshot"]["type"], repository=body["repository"], digest=digest)
    (Path(data_path) / "derived.json").write_text(json.dumps(dict(project=project, grants=[rule])))
    return token


def scan(keys, generation=0, source="c1", producer="index", repository="org/web", name="route"):
    items = [dict(title=x, source=f"API @ {source}", values=dict(name=x, repo=repository), type=name) for x in keys]
    return dict(request_id=uid(), version=2, producer=producer, repository=repository, items=items,
                source_revision=source, snapshot=dict(complete=True, type=name, generation=generation, count=len(keys)))


class ReadingRules(unittest.TestCase):
    def test_integration_must_match_both_the_mark_and_the_observation(self):
        guard = Integration(2, "B")
        guard.require_current(Integration(2, "B"), "B")
        for current, revision in [(None, "B"), (Integration(1, "B"), "B"),
                                  (Integration(2, "C"), "B"), (guard, "A")]:
            with self.assertRaises(ReadingConflict):
                guard.require_current(current, revision)
        for value in (None, True, 0, 1.0, 2**53):
            with self.assertRaises(Rejection):
                Integration(value, "B")

    def test_domain_and_use_case_are_isolated(self):
        for file in ("reading_domain.py", "reading_application.py"):
            code = Path(__file__).with_name(file).read_text()
            for node in ast.walk(ast.parse(code)):
                self.assertNotIsInstance(node, ast.Import)
                if isinstance(node, ast.ImportFrom):
                    self.assertIn(node.module, {"dataclasses", "typing", "key_domain", "batch_domain", "reading_domain", "reference_domain"})
        for value in (True, 1.0, -1, 2**53):
            with self.assertRaises(Rejection):
                advance(value, 1)
        with self.assertRaises(ReadingConflict):
            advance(0, 1)

    def test_owned_set_checked_before_one_publication(self):
        spec = Declaration.declare("route", "map", "team", "repository", "repo", ["name"],
                                   dict(name="string", repo="string"))

        class Fake:
            writes = 0

            def identity(self, kind): return spec
            def derived(self, kind): return True
            def validate(self, kind, values): pass
            def occupant(self, key): return dict(B="b", X="other").get(dict(key.parts)["name"])
            def previous(self, scope): return 1, {"a": 2, "b": 3}

            def publish(self, origin, replacement):
                self.writes += 1
                return replacement

        store = Fake()
        coverage = Coverage(Scope("index", "org/web", "route"), 1, 2, True)
        origin = Origin("index", "c2", "org/web", None, None)
        with self.assertRaises(ReadingConflict):
            submit(coverage, origin, scan("BX")["items"], store, store)
        self.assertEqual(store.writes, 0)
        plan = submit(coverage, origin, scan("BC")["items"], store, store)
        self.assertEqual((store.writes, plan.retire[0].subject, plan.keep[0][1].subject), (1, "a", "b"))


class Readings(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.memory = Memory(self.folder / "db", "fixture")
        self.store = Knowledge(self.memory)
        definitions = [dict(kind(name, ["name"], True), origin=origin) for name, origin in [
            ("route", "derived"), ("service", "derived"), ("directive", "norm"), ("report", "reported")]]
        definitions.append(dict(kind("term", ["name"]), origin="derived"))
        self.store.write("catalog", dict(request_id="declare", version=1, concepts=definitions, source="Example",
                                         relations=[dict(id="calls", label="calls", description="call",
                                                         inverse="called", origin="route", target="route")]), True)

    def provision(self, body):
        return grant(self.folder, "fixture", body)

    def write(self, body, token=None):
        return self.store.write("batches", body, False, producer_token=token or self.provision(body))

    def marks(self):
        return self.store.read("readings", {}, False)["readings"]

    def get(self, name, kind="route", repo="org/web"):
        return self.store.get(dict(type=kind, repository=repo, key=dict(name=name)))["item"]

    def call(self, operation, **args):
        return self.store.write(operation, dict(args, request_id=uid(), version=2), True)

    def check_db(self):
        with closing(self.memory.connect()) as db:
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            return {table: [tuple(row) for row in db.execute("SELECT * FROM " + table)] for table in
                    ("fact", "transition_log", "active_key", "edge", "code_reading", "reading_member",
                     "content_change", "receipt", "request_attempt", "assertion", "integration_mark")}

    def test_derived_versions_are_exact_and_auditable(self):
        first = self.write(scan("AB"))["receipt"]
        a, b = self.get("A"), self.get("B")
        self.assertEqual({a["reading"], b["reading"]}, {first["id"]})
        link = self.call("links", type="calls", source="Link", origin=dict(id=b["id"], revision=2),
                         target=dict(id=a["id"], revision=2))
        self.call("review", id=link["id"], revision=1, state="confirmed")
        body = scan("BC", 1, "c2")
        second = self.write(body)["receipt"]
        self.assertIsNone(self.get("A"))
        with self.assertRaises(Missing):
            self.store.read("items", dict(id=a["id"]), True)
        newer = self.get("B")
        self.assertEqual((newer["id"], newer["revision"], newer["reading"]), (b["id"], 3, second["id"]))
        self.assertEqual(newer["source"], "API @ c2")
        record = self.store.read("items", dict(id=newer["id"]), True)
        self.assertEqual(record["links"], [])
        self.assertEqual([x["source"] for x in record["history"]], ["API @ c1", "API @ c2"])
        self.assertEqual([x["actor"] for x in record["history"]], ["producer/index"] * 2)
        self.assertEqual(self.get("C")["reading"], second["id"])
        self.assertEqual(self.store.read("pending", {}, True)["items"], [])
        self.check_db()

    def test_zero_is_scoped_and_two_clocks_are_independent(self):
        self.write(scan("AB"))
        self.assertIsNone(self.marks()[0]["integrated"])
        self.write(scan("X", producer="other"))
        self.write(scan("A", repository="org/app"))
        self.write(scan("A", name="service"))
        self.call("integrations", repository="org/web", generation=0, source_revision="c4", source="CI")
        integration = dict(repository="org/web", generation=0, source_revision="c3", source="CI")
        with self.assertRaises(Conflict):
            self.call("integrations", **integration)
        with self.assertRaises(PermissionError):
            self.store.write("integrations", dict(integration, request_id=uid(), version=2), False)
        before = self.check_db()
        with self.assertRaises(Conflict):
            self.write(scan("X", 1, "c2"))
        self.assertEqual(before, self.check_db())
        zero = self.write(scan("", 1, "c3"))["receipt"]
        self.assertIsNone(self.get("A"))
        self.assertTrue(self.get("X") and self.get("A", repo="org/app") and self.get("A", "service"))
        self.assertEqual(len(self.marks()), 4)
        mark, = [r for r in self.marks() if r["id"] == zero["id"]]
        self.assertEqual((mark["generation"], mark["count"], mark["source_revision"], mark["integrated"]),
                         (2, 0, "c3", "c4"))
        with self.assertRaises(Conflict):
            self.write(scan("AB", 1, "c1"))
        self.assertIsNone(self.get("B"))

    def test_sync_guard_is_attested_and_checked_in_the_publication_transaction(self):
        scope = dict(repository="org/web", producer="index", type="route")
        def state(**changes):
            return self.store.read("sync", scope | changes, False)

        self.assertEqual(state(), dict(scope=scope, integration=None, reading=None))
        body = scan("AB")
        body["snapshot"]["integration_generation"] = 1
        token = self.provision(body)
        with self.assertRaises(Conflict):
            self.write(body, token)
        self.call("integrations", repository="org/web", generation=0, source_revision="c1", source="fixture")
        first = state()
        self.assertEqual(first["integration"], dict(generation=1, source_revision="c1"))
        self.assertIsNone(first["reading"])
        stripped = dict(body, snapshot=scan("AB")["snapshot"])
        with self.assertRaises(PermissionError):
            self.write(stripped, token)
        # Another event wins, without publishing any reading.
        self.call("integrations", repository="org/web", generation=1, source_revision="c2", source="fixture")
        with self.assertRaises(Conflict):
            self.write(body, token)
        body["snapshot"]["integration_generation"] = 2
        with self.assertRaises(Conflict):
            self.write(body)
        self.assertIsNone(state()["reading"])
        body["source_revision"] = "c2"
        token = self.provision(body)
        receipt = self.write(body, token)["receipt"]
        self.assertEqual(state()["reading"]["id"], receipt["id"])
        self.assertIsNone(state(producer="other")["reading"])
        self.assertIsNone(state(type="service")["reading"])
        self.assertIsNone(state(repository="elsewhere")["integration"])
        self.call("integrations", repository="org/web", generation=2, source_revision="c3", source="fixture")
        self.assertTrue(self.write(body, token)["replayed"])
        self.assertEqual(state()["integration"]["source_revision"], "c3")
        self.assertEqual(state()["reading"]["source_revision"], "c2")

    def test_no_self_authority_or_receipt_after_revocation(self):
        body = scan("AB")
        token = self.provision(body)
        for review in (True, False):
            with self.assertRaises(PermissionError):
                self.store.write("batches", body, review)
        for candidate in (dict(body, producer="X"), dict(body, repository="R"), scan("", name="service"),
                          dict(body, items=[]), dict(body, source_revision="c2")):
            with self.assertRaises(PermissionError):
                self.write(candidate, token)
        with self.assertRaises(PermissionError):
            self.write(body, "x" * 32)
        with self.assertRaises(PermissionError):
            self.store.write("items", body, False, producer_token=token)
        receipt = self.write(body, token)
        self.store = Knowledge(self.memory)
        self.assertEqual(self.write(body, token), dict(receipt, replayed=True))
        with self.assertRaises(Conflict):
            self.write(dict(body, source_revision="c2"), token)
        grant(self.folder, "fixture", scan("CD"), token)
        with self.assertRaises(PermissionError):
            self.write(body, token)
        grant(self.folder, "other-project", body, token)
        with self.assertRaises(PermissionError):
            self.write(body, token)
        (self.folder / "derived.json").write_text("{}")
        with self.assertRaises(PermissionError):
            self.write(body, token)
        self.assertEqual(len(self.check_db()["code_reading"]), 1)

    def test_partial_invalid_and_manual_cannot_replace(self):
        self.write(scan("AB"))
        before = self.check_db()
        for bad in [dict(count=3), dict(count=True), dict(complete=False), dict(complete=1),
                    dict(generation=True), dict(generation=-1)]:
            data = scan("", 1, "c2")
            data["snapshot"].update(bad)
            with self.assertRaises(Rejection):
                self.write(data)
        for name in ("term", "directive", "report", "unknown"):
            with self.assertRaises(Rejection):
                self.write(scan("", name=name))
        for bad in (dict(values={}), dict(base={}), dict(type="service"), dict(source="user@example.com"),
                    dict(values=dict(repo="org/app", name="C")), dict(values=dict(repo="org/web", name="B"))):
            data = scan("BC", 1)
            data["items"][1].update(bad)
            with self.assertRaises(Rejection) as rejection:
                self.write(data)
            self.assertEqual(rejection.exception.position, 2)
        for field in ("repository", "snapshot"):
            body = scan("BC", 1)
            token = self.provision(body)
            del body[field]
            with self.assertRaises(PermissionError):
                self.write(body, token)
        self.assertEqual(before, self.check_db())

    def test_manual_and_technical_ownership_are_distinct(self):
        raw = scan("A")["items"][0]
        draft = self.call("items", **raw)
        self.call("review", id=draft["id"], revision=1, state="confirmed")
        with self.assertRaises(Conflict):
            self.write(scan("A"))
        self.write(scan("B"))
        b = self.get("B")
        base = dict(id=b["id"], revision=b["revision"])
        with self.assertRaises(Conflict):
            self.call("review", **base, state="withdrawn")
        data = scan("B")
        del data["snapshot"]
        data["items"][0]["base"] = base
        with self.assertRaises(Rejection):
            self.store.write("batches", data, False)
        self.write(scan("", 1))
        self.assertEqual(self.get("A")["id"], draft["id"])
        self.write(scan("B", 2))
        self.assertNotEqual(b["id"], self.get("B")["id"])

    def test_failure_after_writes_rolls_back_every_projection(self):
        self.write(scan("AB"))
        before = self.check_db()
        with closing(self.memory.connect()) as db, db:
            db.execute("""CREATE TRIGGER stop_reading BEFORE INSERT ON receipt
                        BEGIN SELECT RAISE(ABORT,'cut'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.write(scan("BC", 1, "c2"))
        self.assertEqual(before, self.check_db())

    def test_two_identical_writers_get_one_receipt(self):
        body = scan("AB")
        token = self.provision(body)
        with ThreadPoolExecutor(2) as pool:
            result = list(pool.map(lambda _: self.write(body, token), range(2)))
        self.assertEqual(sorted(r["replayed"] for r in result), [False, True])
        self.assertEqual(result[0]["receipt"], result[1]["receipt"])
        self.assertEqual(len(self.check_db()["code_reading"]), 1)

    def test_two_attested_manifests_from_same_generation_cannot_both_win(self):
        requests = [scan("AB"), scan("CD")]
        rules, tokens = [], []
        file = self.folder / "derived.json"
        for body in requests:
            tokens.append(self.provision(body))
            rules.extend(json.loads(file.read_text())["grants"])
        file.write_text(json.dumps(dict(project="fixture", grants=rules)))

        def race(i):
            try:
                self.write(requests[i], tokens[i])
                return True
            except Conflict:
                return False

        with ThreadPoolExecutor(2) as pool:
            result = list(pool.map(race, (0, 1)))
        self.assertEqual(sum(result), 1)
        self.assertEqual([x for x in "ABCD" if self.get(x)], list("AB" if result[0] else "CD"))
        self.assertEqual(len(self.check_db()["code_reading"]), 1)
