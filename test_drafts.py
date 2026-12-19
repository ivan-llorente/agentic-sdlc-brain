"""Private handoff, isolated from the public inventory and the review queue."""
from contextlib import closing
from dataclasses import asdict, replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from uuid import uuid4

from draft_application import reopen, submit
from draft_domain import Citation, Draft, DraftConflict, Record, Verdict, digest
from knowledge import Knowledge, Missing
from memory import Conflict, Memory


def example():
    return Draft("test", "service", "org/web", "public.json", "v1", "workshop",
                 '{"schema":1}', '{"name":"example"}', "a" * 64, None)


def accept(draft):
    return Verdict(draft.id, draft.proposal_id, "person", "accepted", "Checked")


class Rules(unittest.TestCase):
    def test_decision_is_final_for_one_exact_submission(self):
        item = example()
        verdict = accept(item)
        store = Mock()
        store.load.return_value = None
        self.assertEqual(submit(store, item), item.id)
        store.insert.assert_called_once_with(item)
        store.load.return_value = Record(item)
        for wrong in (replace(verdict, proposal_id="b"*64), replace(verdict, draft_id="c"*64)):
            with self.assertRaises(DraftConflict):
                reopen(store, item.id, wrong)
        store.record.assert_not_called()
        record, visible = reopen(store, item.id, verdict)
        self.assertIsNone(visible)
        store.load.return_value = record
        reopen(store, item.id, verdict)
        for change in (dict(reviewer="other"), dict(decision="rejected"), dict(reason="Changed")):
            with self.assertRaises(DraftConflict):
                reopen(store, item.id, replace(verdict, **change))
        store.record.assert_called_once_with(verdict)

    def test_current_visibility_and_provenance_checked_before_action(self):
        pin = Citation(str(uuid4()), 2, digest("Inventory"))
        item = replace(example(), citation=pin)
        store = Mock()
        store.load.return_value = Record(item)
        target = dict(id=pin.id, revision=2, source="Inventory")
        for unavailable in (None, dict(target, id=str(uuid4())), dict(target, revision=3),
                            dict(target, source="Other")):
            store.visible.return_value = unavailable
            self.assertFalse(reopen(store, item.id)[1])
            with self.assertRaises(DraftConflict):
                submit(store, item)
            with self.assertRaises(DraftConflict):
                reopen(store, item.id, accept(item))
        store.record.assert_not_called()
        store.visible.return_value = target
        self.assertTrue(reopen(store, item.id, accept(item))[1])
        store.visible.return_value = None
        store.load.return_value = Record(item, accept(item))
        result, visible = reopen(store, item.id, accept(item))
        self.assertFalse(visible)
        self.assertEqual(result.verdict, accept(item))
        store.record.assert_called_once()


class Persistence(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.memory = Memory(Path(folder.name) / "db", "test")
        self.store = Knowledge(self.memory)
        self.item = example()

    def send(self, **changes):
        return self.store.drafts("drafts", asdict(self.item) | changes, False)

    def test_private_export_and_project_scope(self):
        before = self.store.read("catalog", {}, False)
        key = self.send()["id"]
        request = dict(project="test", id=key)
        for route in ("drafts/get", "drafts/list", "drafts/review"):
            with self.assertRaises(PermissionError):
                self.store.drafts(route, request, False)
        with self.assertRaises(Missing):
            self.store.drafts("drafts/get", dict(request, project="elsewhere"), True)
        with self.assertRaises(Missing):
            self.send(project="elsewhere")
        self.assertEqual(self.store.read("catalog", {}, False), before)
        self.assertEqual(self.store.read("pending", {}, True)["items"], [])
        self.assertEqual(self.store.read("items", {}, True)["items"], [])
        self.assertEqual(self.store.read("readings", {}, True)["readings"], [])
        self.assertEqual(list(self.memory.find("", True)), [])
        for i in range(100):
            self.send(revision=str(i))
        def page(after=None):
            return self.store.drafts("drafts/list", dict(project="test", after=after), True)
        first = page()
        last = page(first["ids"][-1])
        self.assertTrue(first["more"])
        self.assertFalse(last["more"])
        self.assertEqual(len(set(first["ids"] + last["ids"])), 101)

    def test_reject_unsafe_material_before_persisting(self):
        for value in ('{"x-prompt":"text"}', '{"Authorization":"opaque"}', '{"p\\u0061ssword":"text"}',
                      '{"example":"Bearer abc"}', '{"a":"https://user:pass@example.org/"}',
                      '{"a":NaN}', '{"a":1,"a":2}', '[]', '{}', '{"key":"' + 'a'*4097 + '"}'):
            for field in ("document", "profile"):
                with self.assertRaises(ValueError):
                    self.send(**{field:value})
        with self.assertRaises(ValueError):
            self.send(origin="token=example")
        self.assertEqual(self.store.drafts("drafts/list", dict(project="test", after=None), True)["ids"], [])
        self.send()
        with self.assertRaises(ValueError):
            self.store.drafts("drafts/review", dict(project="test", verdict=dict(asdict(accept(self.item)),
                                                                                 reason="secret=example")), True)
        with closing(self.memory.connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM draft_verdict").fetchone()[0], 0)

    def test_reopen_checks_both_stored_documents_and_the_decision(self):
        key = self.send()["id"]
        verdict = accept(self.item)
        message = dict(project="test", verdict=asdict(verdict))
        self.store.drafts("drafts/review", message, True)
        self.store = Knowledge(self.memory)
        with closing(self.memory.connect()) as db, db:
            self.assertEqual(list(db.execute("PRAGMA foreign_key_check")), [])
            db.execute("UPDATE draft_verdict SET payload=?",
                       (json.dumps(dict(asdict(verdict), decision="rejected")),))
        with self.assertRaises(Conflict):
            self.store.drafts("drafts/get", dict(project="test", id=key), True)
        with closing(self.memory.connect()) as db, db:
            db.execute("UPDATE draft_verdict SET payload=?", (json.dumps(asdict(verdict)),))
        for field in ("profile", "document"):
            with closing(self.memory.connect()) as db, db:
                db.execute("UPDATE private_draft SET payload=?",
                           (json.dumps(asdict(self.item) | {field:'{"edited":true}'}),))
            with self.assertRaises(Conflict):
                self.store.drafts("drafts/review", message, True)
