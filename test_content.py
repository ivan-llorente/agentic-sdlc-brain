"""One logical subject, many immutable submissions and independent review decisions."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
import sqlite3
import unittest

from batch_application import review
from batch_domain import Base, Current, Outdated, Proposal, Rejection
from key_domain import LogicalKey
from knowledge import Knowledge, Missing
from memory import Conflict
from task_context import context
import test_batches
from test_batches import batch, route, uid


class Decisions(unittest.TestCase):
    def test_domain_and_port_without_infrastructure(self):
        class Fake:
            recorded = []
            def current(self, proposal):
                return self.row
            def record(self, updated):
                self.recorded.append(updated)
        port = Fake()
        key = LogicalKey("item", "web", ())
        base = Base("one", 2)
        candidate = Proposal("v2", "API", {"path": "here"}, key, base)
        current = Current(base, key, ("path", "here"))
        for invalid in [None, replace(current, base=Base("other", 2)), replace(current, base=Base("one", 3)),
                        replace(current, key=replace(key, repository="tools")), replace(current, location=("path", "there"))]:
            port.row = invalid
            with self.assertRaises(Outdated):
                review(candidate, "confirmed", port)
        self.assertFalse(port.recorded)
        review(candidate, "dismissed", port)
        port.row = current
        review(candidate, "confirmed", port)
        self.assertEqual(port.recorded, [None, Base("one", 3)])


class Content(unittest.TestCase):
    def setUp(self):
        test_batches.BatchTest.setUp(self)
        self.version = 2
        self.original = batch()
        self.original["items"][1]["values"]["flag"] = False
        self.first = self.write("batches", self.original)["receipt"]
        self.target = self.confirm(self.first["items"][1])
        self.base = dict(id=self.target["id"], revision=2)

    def write(self, path, body, reviewer=False):
        return self.store.write(path, dict(dict(request_id=uid(), version=self.version), **body), reviewer)

    def confirm(self, item, state="confirmed", **fields):
        return self.write("review", dict(id=item["id"], revision=item["revision"], state=state, **fields), True)

    def change(self, **fields):
        return dict(batch(), items=[dict(dict(route("GET"), base=self.base, title="Changed", source="new"), **fields)])

    def offer(self, **fields):
        return self.write("batches", self.change(**fields))["receipt"]["items"][0]

    def read(self, reviewer=True):
        return self.store.read("items", {"id": self.base["id"]}, reviewer)

    def test_parallel_retries_and_history(self):
        body = self.change()
        receipt = self.write("batches", body)
        first = receipt["receipt"]["items"][0]
        other = self.offer(title="Different")
        self.assertNotEqual(first["id"], self.base["id"])
        self.assertIs(self.read()["item"]["values"]["flag"], False)
        with self.assertRaises(PermissionError):
            self.write("review", dict(id=first["id"], revision=1, base=self.base, state="confirmed"))
        with self.assertRaises((Conflict, ValueError)):
            self.confirm(first)
        with self.assertRaises(Conflict):
            self.confirm(first, base=dict(self.base, revision=3))
        def attempt(item):
            try:
                return self.confirm(item, base=self.base)
            except Conflict:
                return None
        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(attempt, [first, other]))
        self.assertEqual(outcomes.count(None), 1)
        self.store = Knowledge(self.memory)
        self.assertEqual(self.write("batches", body), dict(receipt, replayed=True))
        pending, = self.store.read("pending", {}, True)["changes"]
        self.assertTrue(pending["obsolete"])
        self.confirm(pending, "dismissed", base=self.base)
        record = self.read()
        self.assertEqual(record["item"]["revision"], 3)
        self.assertNotIn("flag", record["item"]["values"])
        self.assertEqual([x["source"] for x in record["history"]], ["API", "new"])
        self.assertEqual(record["history"][0]["batch"]["id"], self.first["batch_id"])
        self.assertEqual(record["history"][1]["batch"], record["item"]["batch"])
        self.assertNotIn("history", self.read(False))
        self.assertNotIn("batch", self.read(False)["item"])

    def test_same_revision_other_key_and_atomic_failure(self):
        other = self.confirm(self.first["items"][2])
        for bad in [dict(self.base, id=other["id"]), dict(self.base, revision=3), None,
                    dict(self.base, state="confirmed"), dict(self.base, revision=True)]:
            data = self.change(base=bad)
            data["items"].insert(0, route("PATCH"))
            with self.assertRaises(Rejection) as e:
                self.write("batches", data)
            self.assertEqual(e.exception.position, 2)
        with self.assertRaises(Rejection):
            self.offer(values=route("POST")["values"])
        self.assertEqual(len(self.store.read("pending", {}, True)["items"]), 1)
        item = self.offer()
        with closing(self.memory.connect()) as db, db:
            db.execute("""CREATE TRIGGER stop_review BEFORE INSERT ON receipt WHEN NEW.operation='review'
                        BEGIN SELECT RAISE(ABORT,'test'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.confirm(item, base=self.base)
        self.assertEqual(self.read()["item"]["revision"], 2)
        self.assertFalse(self.store.read("pending", {}, True)["changes"][0]["obsolete"])

    def test_retirement_reuse_and_old_receipts(self):
        proposed = self.offer()
        req = dict(id=proposed["id"], revision=1, base=self.base, state="confirmed", request_id=uid())
        result = self.write("review", req, True)
        stale = self.offer(base=dict(self.base, revision=3))
        self.confirm(result, "withdrawn")
        self.assertEqual(self.write("review", req, True), result)
        with self.assertRaises(Missing):
            self.read()
        self.assertFalse(self.store.read("pending", {}, True).get("changes"))
        new = self.write("batches", batch())["receipt"]["items"][1]
        self.confirm(new)
        with self.assertRaises(Conflict):
            self.confirm(stale, base=dict(self.base, revision=3))
        with self.assertRaises(Rejection):
            self.offer()
        self.assertNotEqual(new["id"], result["id"])

    def test_scoped_singleton_and_three_versions(self):
        item = self.first["items"][0]
        self.confirm(item)
        original = self.original["items"][0]
        remote = dict(original, values=dict(repo="other"))
        foreign = self.write("batches", dict(batch(), repository="other", items=[remote]))
        self.confirm(foreign["receipt"]["items"][0])
        for revision in (2, 3):
            base = dict(id=item["id"], revision=revision)
            data = dict(batch(), items=[dict(original, base=base, source="v"+str(revision))])
            change = self.write("batches", data)["receipt"]["items"][0]
            self.confirm(change, base=base)
        result = self.store.read("items", {"id": item["id"]}, True)
        self.assertEqual([r["revision"] for r in result["history"]], [2,3,4])
        self.assertEqual(result["item"]["batch"]["id"], result["history"][-1]["batch"]["id"])
        self.assertEqual(self.store.get(dict(type="inventory", single=True, repository="other"))["item"]["revision"], 2)

    def test_edges_and_knowledge_cut_keep_exact_version(self):
        origin = self.memory.propose(dict(kind="ADR", title="Choice", body="Because", source="Review"), "cli")
        self.memory.review(dict(origin, state="confirmed"))
        decision = dict(id=origin["id"], revision=2)
        relation = dict(id="uses", origin="decision", target="route", label="uses", inverse="used by", description="API")
        self.write("catalog", dict(source="Model", concepts=[], relations=[relation]), True)
        self.version = 3
        def cite(base):
            proposal = self.write("links", dict(type="uses", origin=decision, target=base, source="Record"))
            self.confirm(proposal)
        cite(self.base)
        when = self.read()["links"][0]["changed"]
        item = self.write("batches", dict(self.change(), version=3))["receipt"]["items"][0]
        result = self.confirm(item, base=self.base)
        self.assertFalse(self.read()["links"])
        args = dict(known_at=when, subjects=[dict(type="route", title="Drafts", values=dict(method="GET"))])
        prior, = context(self.memory, args, context(self.memory, args)["snapshot"])["results"]
        self.assertEqual(prior["item"]["revision"], 2)
        self.assertEqual(prior["links"][0]["dst_rev"], 2)
        cite(dict(id=result["id"], revision=3))
        self.assertEqual([r["dst_rev"] for r in self.read()["links"]], [3])
        self.assertEqual([r["version"] for r in self.read()["history"]], [2,3])
        self.confirm(result, "withdrawn")
        self.assertEqual(context(self.memory, args, context(self.memory, args)["snapshot"])["results"],
                         [dict(status="unresolved")])
        with closing(self.memory.connect()) as db:
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_move_keeps_original_when_revision_removes_optional_field(self):
        from test_keys import kind
        entry = kind("glossary", ["code"])
        entry["properties"].append(dict(id="alias", label="Alias", required=False, primitive="string"))
        self.write("catalog", dict(source="Terms", concepts=[entry], relations=[]), True)
        self.version = 3
        item = dict(type="glossary", title="Entry", values=dict(code="x", alias="A"), source="Original")
        active = self.confirm(self.write("items", item))
        base = dict(id=active["id"], revision=2)
        move = self.write("moves", dict(subject=dict(type="glossary", values=item["values"]), field="alias",
                                       destination="B", valid_from="2025-03-08T10:00:00Z", source="Rename"))
        changed = dict(item, values=dict(code="x"), base=base)
        proposed = self.write("batches", dict(items=[changed], producer="team", source_revision="src"))
        self.confirm(proposed["receipt"]["items"][0], base=base)
        row, = self.store.read("pending", {}, True)["moves"]
        self.assertEqual((row["original"], row["obsolete"]), ("A", True))
        with self.assertRaises(Conflict):
            self.confirm(move)
        packet = dict(subjects=[dict(type="glossary", values=dict(code="x"))])
        result, = context(self.memory, packet, context(self.memory, packet)["snapshot"])["results"]
        self.assertEqual(result["item"]["revision"], 3)
