"""A producer can identify a missing item. Only a reviewer may retire it."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
import sqlite3
import unittest

from batch_application import review_withdrawal
from batch_domain import Base, Current, Outdated, Rejection, Withdrawal
from key_domain import LogicalKey
from knowledge import Knowledge, Missing
from memory import Conflict
from task_context import context
from test_batches import batch, route, uid
import test_content


class WithdrawalDecision(unittest.TestCase):
    def test_exact_identity_and_seen_impact_without_io(self):
        class Fake:
            saved = []
            def current(self, proposal):
                return self.visible
            def impact(self, subject):
                return "snapshot"
            def record(self, withdrawn, impact):
                self.saved.append((withdrawn, impact))

        port = Fake()
        key = LogicalKey("artifact", "repo", (("code", "A"),))
        base = Base("one", 4)
        removal = Withdrawal(key, base, "Archived", "Minutes")
        current = Current(base, key, ("alias", "here"))
        for port.visible in (None, replace(current, key=replace(key, repository="elsewhere")),
                             replace(current, base=Base("other", 4)), replace(current, base=Base("one", 5))):
            with self.assertRaises(Outdated):
                review_withdrawal(removal, "withdrawn", "snapshot", port)
        review_withdrawal(removal, "dismissed", "snapshot", port)
        port.visible = current
        for state, snapshot in (("confirmed", "snapshot"), ("withdrawn", "old")):
            with self.assertRaises(Outdated):
                review_withdrawal(removal, state, snapshot, port)
        review_withdrawal(removal, "withdrawn", "snapshot", port)
        self.assertEqual(port.saved, [(None, "snapshot"), (Base("one", 5), "snapshot")])


class Withdrawals(unittest.TestCase):
    setUp = test_content.Content.setUp
    write = test_content.Content.write
    confirm = test_content.Content.confirm
    read = test_content.Content.read

    def intent(self, **fields):
        item = dict(type="route", operation="withdraw", key=dict(method="GET", path="/drafts"),
                    reason="Retired", source="Amendment 2", base=self.base)
        return dict(batch(), items=[dict(item, **fields)], version=self.version)

    def pending(self):
        return self.store.read("pending", {}, True).get("withdrawals", [])

    def offer(self):
        receipt = self.write("batches", self.intent())["receipt"]
        return next(r for r in self.pending() if r["id"] == receipt["items"][0]["id"])

    def decision(self, p, state="withdrawn"):
        return dict(id=p["id"], revision=1, base=p["base"], state=state, impact=p["impact"], request_id=uid())

    def test_invalid_operation_aborts_mixed_batch(self):
        for args in [dict(key={}), dict(key=dict(method="GET", path="/drafts", extra=0)),
                     dict(key=dict(method="GET", path=False)), dict(key=dict(method="GET", path="test@example.com")),
                     dict(reason="token=secret"), dict(source=""), dict(reason=" "), dict(operation="delete"),
                     dict(values={}), dict(single=True), dict(base=None), dict(base=dict(self.base, revision=3))]:
            data = self.intent(**args)
            data["items"].insert(0, route("PATCH"))
            with self.assertRaises(Rejection) as rejection:
                self.write("batches", data)
            self.assertEqual(rejection.exception.position, 2)
        duplicate = self.intent()
        duplicate["items"].append(route("GET"))
        with self.assertRaises(Rejection) as rejection:
            self.write("batches", duplicate)
        self.assertEqual(rejection.exception.reason, "duplicate_key")
        with self.assertRaises(Rejection):
            self.write("batches", dict(self.intent(), repository="another"))
        self.assertFalse(self.pending())
        self.assertEqual(len(self.store.read("pending", {}, True)["items"]), 2)
        with closing(self.memory.connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM submission").fetchone()[0], 1)

    def test_explicit_intent_reviewer_and_dismissal(self):
        p = self.offer()
        self.assertEqual((p["current"]["id"], p["batch"]["producer"], p["reason"]),
                         (self.base["id"], "indexer", "Retired"))
        with self.assertRaises(Missing):
            self.store.read("items", dict(id=p["id"]), True)
        with self.assertRaises(PermissionError):
            self.store.read("pending", {}, False)
        with self.assertRaises(PermissionError):
            self.write("review", self.decision(p))
        with self.assertRaises(Conflict):
            self.confirm(p)
        with self.assertRaises(Conflict):
            self.confirm(p, "confirmed", base=self.base)
        for args in [dict(base=dict(self.base, revision=3)), dict(state="confirmed"), dict(impact="wrong")]:
            with self.assertRaises(Conflict):
                self.write("review", dict(self.decision(p), **args), True)
        self.write("review", self.decision(p, "dismissed"), True)
        self.assertFalse(self.pending())
        self.assertEqual(self.read()["item"]["revision"], 2)

    def test_review_race_reuse_replay_and_audit(self):
        body = self.intent()
        receipt = self.write("batches", body)
        first, = self.pending()
        attempts = [self.decision(p) for p in (first, self.offer())]
        def decide(request):
            try:
                return self.write("review", request, True)
            except Conflict:
                return None
        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(decide, attempts))
        self.assertEqual(outcomes.count(None), 1)
        self.store = Knowledge(self.memory)
        self.assertFalse(self.pending())
        with self.assertRaises(Missing):
            self.read()
        with closing(self.memory.connect()) as db:
            audit = db.execute("""SELECT actor,state,reason,source,impact FROM withdrawal
                JOIN withdrawal_review USING(proposal) JOIN latest_assertion ON id=proposal""").fetchone()
            self.assertEqual(tuple(audit), ("local-reviewer", "applied", "Retired", "Amendment 2", first["impact"]))
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
        row = self.confirm(self.write("batches", batch())["receipt"]["items"][1])
        self.assertEqual(self.write("batches", body), dict(receipt, replayed=True))
        self.assertEqual([decide(a) for a in attempts], outcomes)
        self.assertNotEqual(row["id"], self.base["id"])
        self.assertEqual(self.store.get(dict(type="route", key=first["key"], repository="acme/web"))["item"]["id"],
                         row["id"])
        with self.assertRaises(Rejection):
            self.write("batches", self.intent())

    def test_stale_after_revision_can_only_dismiss(self):
        proposal = self.offer()
        edit = dict(batch(), items=[dict(route("GET"), base=self.base, title="New")])
        self.confirm(self.write("batches", edit)["receipt"]["items"][0], base=self.base)
        self.assertTrue(self.pending()[0]["obsolete"])
        with self.assertRaises(Conflict):
            self.write("review", self.decision(proposal), True)
        self.write("review", self.decision(proposal, "dismissed"), True)
        self.assertEqual(self.read()["item"]["title"], "New")

    def test_singleton_mixed_batch_keeps_other_repository(self):
        item = self.confirm(self.first["items"][0])
        base = dict(id=item["id"], revision=2)
        other = dict(batch()["items"][0], values=dict(repo="another"))
        twin = self.write("batches", dict(batch(), repository="another", items=[other]))
        self.confirm(twin["receipt"]["items"][0])
        item = dict(operation="withdraw", type="inventory", single=True, base=base, source="Catalog", reason="End")
        for bad in [dict(item, single=1), dict(item, key={})]:
            with self.assertRaises(Rejection):
                self.write("batches", dict(batch(), items=[bad]))
        self.write("batches", dict(batch(), items=[item, route("PATCH")]))
        row, = self.pending()
        self.assertIs(row["single"], True)
        self.write("review", self.decision(row), True)
        self.assertIsNone(self.store.get(dict(type="inventory", single=True, repository="acme/web"))["item"])
        self.assertIsNotNone(self.store.get(dict(type="inventory", single=True, repository="another"))["item"])
        self.assertEqual(len(self.store.read("pending", {}, True)["items"]), 2)

    def test_citation_change_invalidates_review_and_historical_context(self):
        relation = dict(id="uses", origin="route", target="route", label="uses", inverse="used by", description="API")
        self.write("catalog", dict(source="Model", concepts=[], relations=[relation]), True)
        self.version = 3
        before = self.offer()
        other = self.confirm(self.first["items"][2])
        link = self.write("links", dict(type="uses", origin=dict(id=other["id"], revision=2),
                                        target=self.base, source="Spec"))
        self.confirm(link)
        with self.assertRaises(Conflict):
            self.write("review", self.decision(before), True)
        after, = self.pending()
        self.assertEqual(after["links"][0]["other"]["id"], other["id"])
        args = dict(known_at=after["links"][0]["changed"], subjects=[dict(id=i["id"]) for i in [other, self.base]])
        old = context(self.memory, args)["snapshot"]
        self.write("review", self.decision(after), True)
        with self.assertRaises(Conflict):
            context(self.memory, args, old)
        visible, missing = context(self.memory, args, context(self.memory, args)["snapshot"])["results"]
        self.assertFalse(visible["links"])
        self.assertEqual(missing, {"status": "unresolved"})
        self.assertFalse(self.store.read("items", dict(id=other["id"]), True)["links"])

    def test_lost_receipt_rolls_back_key_and_proposal(self):
        proposal = self.offer()
        with closing(self.memory.connect()) as db, db:
            db.execute("""CREATE TRIGGER stop_review BEFORE INSERT ON receipt WHEN NEW.operation='review'
                        BEGIN SELECT RAISE(ABORT,'test'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.write("review", self.decision(proposal), True)
        self.assertEqual(self.pending()[0], proposal)
        self.assertTrue(self.store.get(dict(type="route", key=proposal["key"], repository="acme/web"))["item"])
