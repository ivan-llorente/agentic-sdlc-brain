"""Location claims on arbitrary concepts, under the current review boundary."""
import json
import unittest
from unittest.mock import patch

from knowledge import Knowledge, Missing
from memory import Conflict
from task_context import context
import test_knowledge
from test_knowledge import uid


def day(n):
    return f"2025-03-{n:02d}T00:00:00Z"


class LocationsTest(unittest.TestCase):
    def setUp(self):
        self.stamp = day(1)
        for module in ("knowledge", "memory", "locations"):
            clock = patch(module + ".now", side_effect=lambda: self.stamp)
            clock.start()
            self.addCleanup(clock.stop)
        self.example = test_knowledge.KnowledgeTest()
        self.addCleanup(self.example.doCleanups)
        self.example.setUp()
        self.store, self.memory = self.example.store, self.example.memory
        self.prop = self.example.prop
        self.fact = dict(self.example.fact, location=dict(field=self.prop, valid_from=day(1)))
        self.move = dict(request_id=uid(), version=2, source="Witness v3", subject=self.selector("UTC"),
                         field=self.prop, destination="GMT", valid_from=day(8))

    def selector(self, value):
        return dict(type=self.example.kind, values={self.prop: value})

    def review(self, obj, state="confirmed"):
        return self.store.write("review", dict(id=obj["id"], revision=obj["revision"],
                                                request_id=uid(), state=state, version=2), True)

    def packet(self, *subjects, **cut):
        body = dict(subjects=list(subjects), **cut)
        return context(self.memory, body, context(self.memory, body)["snapshot"])["results"]

    def test_late_evidence_and_current_access(self):
        target = self.example.confirm("items", self.fact)
        self.stamp = day(12)
        receipt = self.store.write("moves", self.move, False)
        with self.assertRaises(PermissionError):
            self.store.write("review", dict(receipt, request_id=uid(), version=2, state="confirmed"), False)
        self.assertEqual(self.packet(self.selector("UTC"))[0]["reason"], "verify_location")
        self.stamp = day(13)
        confirmed = self.review(receipt)
        self.stamp = day(14)
        self.example.confirm("links", dict(version=2, request_id=uid(), type=self.example.rel,
                             origin=self.example.origin, target=target, source="Record v8"))
        self.store = Knowledge(self.memory)
        self.assertEqual(receipt, self.store.write("moves", self.move, False))
        with self.assertRaises(Conflict):
            self.store.write("moves", dict(self.move, source="other"), False)
        subjects = self.selector("UTC"), self.selector("GMT")
        old, unseen = self.packet(*subjects, valid_at=day(9), known_at=day(9))
        self.assertEqual(old["item"]["id"], target["id"])
        self.assertEqual(old["status"], "no_visible_links")
        self.assertEqual(unseen, {"status": "unresolved"})
        pending, = self.packet(subjects[0], valid_at=day(9), known_at=day(12))
        self.assertEqual(pending["status"], "unresolved")
        before, = self.packet(subjects[0], valid_at=day(7))
        self.assertEqual(before["item"]["id"], target["id"])
        old, new = self.packet(*subjects, valid_at=day(8), known_at=day(13))
        self.assertEqual(old, {"status": "unresolved"})
        self.assertEqual(new["item"]["id"], target["id"])
        self.assertEqual(new["links"], [])
        self.assertEqual(new["item"]["location"]["valid_from"], "2025-03-08T00:00:00.000000+00:00")
        self.assertTrue(new["item"]["location"]["recorded_at"].startswith("2025-03-13"))
        history = self.store.read("locations", {"id": target["id"]}, False)["locations"]
        self.assertEqual([x["id"] for x in history], [target["id"], confirmed["id"]])
        direct, = self.packet(dict(id=self.example.origin["id"]), valid_at=day(9))
        self.assertEqual(direct["links"][0]["other"]["values"], subjects[1]["values"])
        body = dict(subjects=list(subjects), valid_at=day(9), known_at=day(14))
        stamp = context(self.memory, body)["snapshot"]
        self.review(target, "withdrawn")
        with self.assertRaises(Conflict):
            context(self.memory, body, stamp)
        for op in ("locations", "items"):
            with self.assertRaises(Missing):
                self.store.read(op, {"id": target["id"]}, False)
        self.assertEqual(self.packet(*subjects, valid_at=day(9), known_at=day(14)),
                         [{"status": "unresolved"}] * 2)
        self.assertNotIn("Witness", json.dumps(self.example.read(self.example.origin["id"])))

    def test_pending_addition_cannot_shadow_confirmed_transfer(self):
        self.stamp = day(12)
        self.example.confirm("items", self.fact)
        pending = self.store.write("moves", self.move, False)
        destination = dict(self.fact, request_id=uid(), values={self.prop: "GMT"})
        addition = self.store.write("items", destination, False)
        self.review(pending)
        with self.assertRaises(Conflict):
            self.review(addition)
        self.assertEqual(self.packet(self.selector("GMT"))[0]["status"], "no_visible_links")

    def test_competing_fields_keep_their_own_evidence(self):
        self.stamp = day(12)
        extra = dict(id="space", label="Space", primitive="string", required=False)
        definition = dict(self.example.definition, properties=self.example.definition["properties"] + [extra])
        self.store.write("catalog", dict(self.example.patch, request_id=uid(), version=2,
                                         concepts=[definition]), True)
        values = {self.prop: "UTC", "space": "company"}
        def send(path, data):
            return self.store.write(path, dict(data, request_id=uid(), version=3), False)
        def sign(row):
            self.store.write("review", dict(row, state="confirmed", request_id=uid(), version=3), True)
        sign(send("items", dict(self.example.fact, values=values)))
        move = dict(self.move, subject=dict(type=self.example.kind, values=values))
        first = send("moves", move)
        send("moves", dict(move, field="space", destination="other"))
        sign(first)
        stale, = self.store.read("pending", {}, True)["moves"]
        self.assertTrue(stale["obsolete"])
        self.assertEqual(stale["original"], "company")

    def test_legacy_and_competing_claims(self):
        self.stamp = day(12)
        target = self.example.confirm("items", self.example.fact)
        first = self.store.write("moves", self.move, False)
        rival = self.store.write("moves", dict(self.move, destination="WEST", request_id=uid()), False)
        self.review(first)
        with self.assertRaises(Conflict):
            self.review(rival)
        self.review(rival, "dismissed")
        self.assertEqual(self.packet(self.selector("GMT"))[0]["item"]["id"], target["id"])
        self.assertEqual(self.packet(self.selector("UTC"), valid_at=day(7))[0]["item"]["id"], target["id"])
        second = dict(self.move, request_id=uid(), subject=self.selector("GMT"), destination="WEST",
                      valid_from=day(9), source="Revision 2")
        self.review(self.store.write("moves", second, False))
        self.assertEqual(self.packet(self.selector("WEST"))[0]["item"]["id"], target["id"])
        self.assertEqual(self.packet(self.selector("GMT"), valid_at=day(8))[0]["item"]["id"], target["id"])

    def test_ambiguity_destination_and_review(self):
        self.stamp = day(12)
        self.example.confirm("items", self.fact)
        pending = self.store.write("moves", self.move, False)
        self.example.confirm("items", dict(self.fact, values={self.prop: "GMT"}, request_id=uid()))
        with self.assertRaises(Conflict):
            self.review(pending)
        self.review(pending, "dismissed")
        self.assertEqual(self.packet(self.selector("UTC"))[0]["status"], "no_visible_links")
        self.example.confirm("items", dict(self.fact, request_id=uid()))
        self.assertEqual(self.packet(self.selector("UTC"))[0]["status"], "ambiguous")
        with self.assertRaises(Conflict):
            self.store.write("moves", dict(self.move, request_id=uid(), destination="WEST"), False)

    def test_invalid_claims(self):
        self.stamp = day(12)
        self.example.confirm("items", self.fact)
        for invalid in [dict(destination="UTC"), dict(field="unknown"), dict(valid_from="2025-03-08"),
                        dict(valid_from="later"), dict(known_at=day(4)), dict(valid_from=day(1)[:-1])]:
            with self.assertRaises((ValueError, KeyError)):
                self.store.write("moves", dict(self.move, **invalid), False)
        self.assertFalse(self.store.read("pending", {}, True)["moves"])
