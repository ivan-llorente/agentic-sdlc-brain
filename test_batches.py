"""One proposal batch is staged and acknowledged in the same transaction."""
import ast
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from batch_application import submit
from batch_domain import Origin, Rejection
from key_domain import Declaration
from knowledge import Knowledge, Missing
from memory import Conflict, Memory
from test_keys import kind, uid
from test_profiles import single


def route(method):
    return dict(type="route", title="Drafts", source="API", values=dict(method=method, path="/drafts", repo="acme/web"))


def batch():
    inventory = dict(type="inventory", title="Services", source="Index", values=dict(repo="acme/web"))
    return dict(version=2, request_id=uid(), repository="acme/web", producer="indexer", source_revision="ab1234",
                observed_at="2025-03-08T09:30:00+01:00", work=dict(system="board", id="T17"),
                items=[inventory, route("GET"), route("POST")])


class BatchRules(unittest.TestCase):
    def test_domain_and_use_case_are_isolated(self):
        for module in ["batch_domain", "batch_application"]:
            tree = ast.parse(Path(__file__).with_name(module + ".py").read_text())
            allowed = {"re", "dataclasses", "typing", "key_domain", "batch_domain"}
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    self.assertTrue(all(alias.name in allowed for alias in node.names))
                if isinstance(node, ast.ImportFrom):
                    self.assertIn(node.module, allowed)

    def test_stage_once_after_complete_validation(self):
        class Fake:
            calls = 0

            def identity(self, kind):
                return Declaration.declare(kind, "api", "Product", "repository", "repo",
                                           ["method", "path"], {"repo": "string", "method": "string", "path": "string"})

            def validate(self, kind, values):
                if "bad" in values:
                    raise ValueError()

            def stage(self, group):
                self.calls += 1
                return dict(count=len(group.proposals))

        fake = Fake()
        source = Origin("indexer", "rev", "acme/web", None, None)
        invalid = route("POST")
        invalid["values"]["bad"] = True
        for other in (invalid, route("GET")):
            with self.assertRaises(Rejection):
                submit(source, [route("GET"), other], fake, fake)
        self.assertEqual(fake.calls, 0)
        self.assertEqual(submit(source, [route("GET"), route("POST")], fake, fake), {"count": 2})
        self.assertEqual(fake.calls, 1)


class BatchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.memory = Memory(Path(tmp.name) / "db", "lab")
        self.store = Knowledge(self.memory)
        route_type = kind("route", ["method", "path"], True)
        route_type["references"] = [dict(field="calls", targets=["inventory"], cardinality="one", by="key")]
        route_type["properties"].append(dict(id="flag", label="Flag", required=False, primitive="boolean"))
        self.store.write("catalog", dict(request_id=uid(), version=1, source="index",
                         concepts=[single(), route_type, dict(kind("policy", ["code"]), origin="norm")],
                         relations=[]), True)

    def send(self, data):
        return self.store.write("batches", data, False)

    def review(self, item, state="confirmed"):
        return self.store.write("review", dict(request_id=uid(), version=2, id=item["id"],
                                revision=item["revision"], state=state), True)

    def assert_clean(self):
        with closing(self.memory.connect()) as db:
            for table in ("assertion", "submission", "submission_item", "fact", "transition_log", "active_key"):
                self.assertEqual(db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0], 0)
            for table in ("receipt", "request_attempt"):
                self.assertEqual(db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0], 1)  # catalog
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_provenance_visible_to_reviewer_only_and_approval_per_item(self):
        data = batch()
        result = self.send(data)
        receipt = result["receipt"]
        self.assertFalse(result["replayed"])
        self.assertEqual(self.store.read("items", {}, False)["items"], [])
        self.assertIsNone(self.store.get(dict(type="inventory", single=True, repository="acme/web"))["item"])
        with self.assertRaises(PermissionError):
            self.store.read("pending", {}, False)
        pending = self.store.read("pending", {}, True)["items"]
        self.assertEqual(len(pending), 3)
        for row in pending:
            info = row["batch"]
            self.assertEqual((info["id"], info["actor"], info["size"]), (receipt["batch_id"], "client", 3))
            self.assertEqual(info["observed_at"], "2025-03-08T08:30:00.000000+00:00")
            self.assertEqual(info["received_at"], receipt["received_at"])
            self.assertEqual(info["work"], data["work"])
            self.assertEqual(row["id"], receipt["items"][info["position"]-1]["id"])
            self.assertEqual(row["source"], data["items"][info["position"]-1]["source"])
        first = receipt["items"][0]
        with self.assertRaises(Missing):
            self.store.read("items", {"id": first["id"]}, False)
        approved = self.review(first)
        self.assertEqual(len(self.store.read("pending", {}, True)["items"]), 2)
        query = {"id": first["id"]}
        self.assertEqual(self.store.read("items", query, True)["item"]["batch"]["id"], receipt["batch_id"])
        self.assertNotIn("batch", self.store.read("items", query, False)["item"])
        self.review(approved, "withdrawn")
        self.assertEqual(self.send(data), dict(receipt=receipt, replayed=True))
        with self.assertRaises(Missing):
            self.store.read("items", query, True)

    def test_invalid_second_item_has_no_effect(self):
        for reason, updates in [
            ("incomplete_key", dict(values=dict(repo="acme/web", path="/only"))),
            ("wrong_scope", dict(values=dict(route("GET")["values"], repo="other"))),
            ("invalid_key", dict(values=dict(route("GET")["values"], method=True))),
            ("invalid_values", dict(values=dict(route("GET")["values"], flag="false"))),
            ("invalid_values", dict(values=dict(route("GET")["values"], calls="secret-name"))),
            ("invalid_item", dict(state="confirmed")),
            ("undeclared_identity", dict(type="unknown")),
            ("sensitive_data", dict(source="person@example.org")),
            ("sensitive_data", dict(title="Bearer " + "x" * 30)),
        ]:
            with self.subTest(reason=reason):
                data = batch()
                data["items"][1].update(updates)
                with self.assertRaises(Rejection) as error:
                    self.send(data)
                self.assertEqual((error.exception.reason, error.exception.position), (reason, 2))
                self.assert_clean()

    def test_envelope_cannot_claim_authority_or_synchronize(self):
        for invalid in [dict(actor="admin"), dict(approved=True), dict(items=[]), dict(replaces=["inventory"]),
                        dict(removed=[]), dict(observed_at="yesterday"), dict(repository=None),
                        dict(work={"id": "T", "system": "https://a:b@example.invalid"}),
                        dict(producer="me@example.com"), dict(read_at="new"), dict(source_revision="ghp_"+"x"*35)]:
            with self.assertRaises(Rejection):
                self.send(dict(batch(), **invalid))
        self.assert_clean()

    def test_duplicate_identity_and_singletons(self):
        data = batch()
        duplicate = route("GET")
        duplicate["values"] = dict(reversed(list(duplicate["values"].items())))
        for pos, entry in [(2, data["items"][0]), (3, duplicate)]:
            with self.assertRaises(Rejection) as error:
                self.send(dict(data, items=data["items"][:pos-1] + [dict(entry, title="Another")]))
            self.assertEqual((error.exception.reason, error.exception.position), ("duplicate_key", pos))
            self.assert_clean()

    def test_mid_write_rollback_includes_receipt_and_links(self):
        with closing(self.memory.connect()) as db, db:
            db.execute("""CREATE TRIGGER stop_batch BEFORE INSERT ON submission_item WHEN NEW.position=2
                          BEGIN SELECT RAISE(ABORT,'test failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.send(batch())
        self.assert_clean()

    def test_racing_retries_restart_and_conflicts(self):
        data = batch()
        with ThreadPoolExecutor(3) as pool:
            results = list(pool.map(self.send, [data] * 3))
        self.assertEqual(sum(r["replayed"] for r in results), 2)
        self.assertTrue(all(r["receipt"] == results[0]["receipt"] for r in results))
        self.store = Knowledge(self.memory)
        self.store.write("catalog", dict(version=2, request_id=uid(), concepts=[kind("new", ["id"])],
                                         source="New", relations=[]), True)
        self.assertTrue(self.send(data)["replayed"])
        for changed in [dict(producer="other"), dict(request_id=uid()), dict(items=list(reversed(data["items"])))]:
            with self.assertRaises(Conflict):
                self.send(dict(data, **changed))
        with closing(self.memory.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM fact").fetchone()[0], 3)
            self.assertEqual(db.execute("SELECT count(*) FROM submission").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM request_attempt WHERE replay=1").fetchone()[0], 3)

    def test_organization_scope_and_norms(self):
        item = dict(type="policy", title="Review", source="Draft", values=dict(code="x"))
        data = dict(request_id=uid(), version=2, producer="editor", source_revision="v1", items=[item])
        with self.assertRaises(Rejection):
            self.send(dict(data, repository="acme/web"))
        self.send(data)
        row, = self.store.read("pending", {}, True)["items"]
        self.assertIsNone(row["batch"]["repository"])
        self.assertIsNone(row["batch"]["observed_at"])
        self.assertIsNone(self.store.get(dict(type="policy", key={"code": "x"}))["item"])
        self.review(row)
        self.assertFalse(self.store.read("catalog", {}, False)["capabilities"]["rules"])
