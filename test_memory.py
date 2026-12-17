import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from memory import Conflict, Memory


class DecisionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "store"
        self.store = Memory(self.path, "sample")
        self.data = dict(kind="MD", title="Conservar referencia",
                         body="La usa Norte hasta migrar a v2.", source="CSV v1 §3")
        self.row = self.store.propose(self.data, "cli")

    def change(self, state, rev=1):
        return self.store.review(dict(self.row, state=state, revision=rev))

    def test_proposal_receipt(self):
        payload = dict(self.data, request_id="example")
        with ThreadPoolExecutor(4) as pool:
            receipts = list(pool.map(lambda _: self.store.propose(payload, "cli"), range(4)))
        self.assertEqual(len({r["id"] for r in receipts}), 1)
        self.assertEqual(sum(r.get("replayed", False) for r in receipts), 3)
        new = next(r for r in receipts if not r.get("replayed"))
        self.store.review(dict(new, state="confirmed"))
        replay = Memory(self.path, "sample").propose(payload, "cli")
        self.assertEqual(replay, dict(new, replayed=True))
        self.assertEqual(len(list(self.store.find())), 1)
        with self.assertRaises(Conflict):
            self.store.propose(dict(payload, body="Otra"), "cli")
        self.assertNotEqual(self.store.propose(payload, "web")["id"], new["id"])
        for bad in (None, "", " " * 7, "x" * 65, 123):
            with self.assertRaises(ValueError):
                self.store.propose(dict(payload, request_id=bad), "cli")

    def test_roundtrip(self):
        self.assertEqual(list(self.store.find()), [])
        self.change("confirmed")
        other = Memory(self.path, "sample")
        item, = other.find("nórte REFERENCIA")
        for k, v in self.data.items():
            self.assertEqual(item[k], v)
        self.assertEqual(item["id"], self.row["id"])
        self.assertEqual(list(other.find("otro")), [])
        self.assertEqual(json.loads(json.dumps(item)), item)

    def test_no_rules_or_asserted_identity(self):
        for extra in [dict(kind="RULE"), dict(state="confirmed"), dict(actor="admin"),
                      dict(title="  "), dict(source=""), dict(body="x"*6001)]:
            with self.assertRaises(ValueError):
                self.store.propose({**self.data, **extra}, "cli")
        with self.assertRaises(Conflict):
            self.change("rule")

    def test_concurrent_review(self):
        def attempt(target):
            try:
                self.change(target)
                return True
            except Conflict:
                return False
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(attempt, ["confirmed", "dismissed"])), 1)

    def test_withdrawal(self):
        self.change("confirmed")
        with self.assertRaises(Conflict):
            self.change("withdrawn")
        self.change("withdrawn", 2)
        self.assertEqual(list(self.store.find()), [])
        with sqlite3.connect(self.path) as db:
            events = db.execute("SELECT state FROM review ORDER BY revision").fetchall()
        self.assertEqual(events, [("pending",), ("confirmed",), ("withdrawn",)])

    def test_dismissed_cannot_reappear(self):
        self.change("dismissed")
        with self.assertRaises(Conflict):
            self.change("confirmed", 2)
        self.assertEqual(list(self.store.find()), [])
        self.assertEqual(list(self.store.find(pending=True)), [])

    def test_project_boundary(self):
        with self.assertRaises(ValueError):
            Memory(self.path, "other")
