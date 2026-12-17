import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from knowledge import Knowledge, Missing
from memory import Conflict, Memory


def uid():
    return "a" + uuid4().hex


class KnowledgeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "db"
        self.memory = Memory(self.path, "demo")
        self.decision = self.memory.propose(dict(kind="ADR", title="Cambio", body="Razón",
                                                 source="Documento v1"), "cli")
        self.memory.review(dict(self.decision, state="confirmed"))
        self.origin = dict(id=self.decision["id"], revision=2)
        self.store = Knowledge(self.memory)
        self.kind, self.prop, self.rel = uid(), uid(), uid()
        self.definition = dict(id=self.kind, label="Ventana", description="Tiempo disponible",
                               properties=[dict(id=self.prop, label="Zona", primitive="string", required=True)])
        self.relation = dict(id=self.rel, origin="decision", target=self.kind, label="limita",
                             inverse="limitada por", description="Horario")
        self.patch = dict(version=1, request_id=uid(), source="Dominio v1",
                          concepts=[self.definition], relations=[self.relation])
        self.store.write("catalog", self.patch, True)
        self.fact = dict(version=2, request_id=uid(), type=self.kind, title="Junio",
                         source="Calendario v1", values={self.prop: "UTC"})

    def read(self, key):
        return self.store.read("items", {"id": key}, False)

    def confirm(self, path, data):
        receipt = self.store.write(path, data, False)
        result = self.store.write("review", dict(receipt, version=2, request_id=uid(), state="confirmed"), True)
        return dict(id=result["id"], revision=result["revision"])

    def connection(self):
        self.target = self.confirm("items", self.fact)
        return dict(version=2, request_id=uid(), type=self.rel, origin=self.origin,
                    target=self.target, source="Acta v1")

    def packet(self, *subjects):
        from task_context import context
        data = {"subjects": list(subjects)}
        preview = context(self.memory, data)
        self.assertEqual(list(preview), ["snapshot"])
        return context(self.memory, data, preview["snapshot"])["results"]

    def test_scoped_resolution_and_no_substitution(self):
        edge = self.connection()
        other = self.confirm("items", dict(self.fact, request_id=uid(), values={self.prop: "GMT"}))
        name = dict(type=self.kind, title=self.fact["title"])
        exact = dict(name, values=self.fact["values"])
        ambiguous, unlinked, missing = self.packet(name, exact, {"id": uid()})
        self.assertEqual(ambiguous["status"], "ambiguous")
        self.assertEqual({c["id"] for c in ambiguous["candidates"]}, {other["id"], self.target["id"]})
        self.assertNotIn("links", ambiguous)
        self.assertEqual(unlinked["status"], "no_visible_links")
        self.assertEqual(missing, {"status": "unresolved"})
        link = self.confirm("links", edge)
        incoming, outgoing = self.packet(dict(type=self.kind, values=self.fact["values"]),
                                         {"id": self.origin["id"]})
        self.assertEqual(incoming["status"], "linked")
        self.assertEqual(incoming["links"][0]["other"]["body"], "Razón")
        self.assertEqual(outgoing["links"][0]["id"], link["id"])
        self.assertEqual([x["links"][0]["direction"] for x in (incoming, outgoing)], ["in", "out"])
        self.store.write("review", dict(link, version=2, request_id=uid(), state="withdrawn"), True)
        self.assertTrue(all(x["status"] == "no_visible_links"
                            for x in self.packet(exact, {"id": self.origin["id"]})))

    def test_invalidate_context_during_handoff(self):
        from task_context import context
        self.confirm("links", self.connection())
        data = dict(subjects=[{"id": self.origin["id"]}, {"id": self.target["id"]}])
        stamp = context(self.memory, data)["snapshot"]
        self.memory.review(dict(self.origin, state="withdrawn"))
        with self.assertRaises(Conflict):
            context(self.memory, data, stamp)
        stale, retained = self.packet(*data["subjects"])
        self.assertEqual(stale, {"status": "unresolved"})
        self.assertEqual(retained["links"], [])
        self.assertNotIn("Razón", json.dumps(retained, ensure_ascii=False))
        self.assertFalse(list(self.memory.find("Razón")))

    def test_concurrent_withdrawal_inside_read(self):
        import task_context
        from unittest.mock import patch
        self.confirm("links", self.connection())
        with closing(self.memory.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
        data = dict(subjects=[{"id": self.origin["id"]}])
        stamp = task_context.context(self.memory, data)["snapshot"]
        original = task_context.resolve

        def withdraw(*args):
            result = original(*args)
            self.store.write("review", dict(self.target, request_id=uid(), state="withdrawn", version=2), True)
            return result

        with patch.object(task_context, "resolve", withdraw), self.assertRaises(Conflict):
            task_context.context(self.memory, data, stamp)
        self.assertEqual(self.read(self.origin["id"])["links"], [])
        with self.assertRaises(Missing):
            self.read(self.target["id"])

    def test_bad_selectors(self):
        from task_context import context
        for subjects in ([], [{}], [{"type": self.kind}], [{"id": uid(), "title": "wrong"}],
                         [{"type": self.kind, "values": {self.prop: 1}}],
                         [{"type": self.kind, "values": {"bogus": False}}],
                         [{"id": uid()}] * 17):
            with self.assertRaises((ValueError, KeyError)):
                context(self.memory, {"subjects": subjects})

    def test_replacement_is_explicit(self):
        rel = dict(self.relation, target="decision", id=uid(), label="sustituye")
        self.store.write("catalog", dict(self.patch, request_id=uid(), version=2,
                                         concepts=[], relations=[rel]), True)
        proposal = self.memory.propose(dict(kind="ADR", title="Cambio nuevo", body="Sustituye al anterior",
                                             source="Documento v2"), "cli")
        self.memory.review(dict(proposal, state="confirmed"))
        edge = self.store.write("links", dict(version=3, request_id=uid(), type=rel["id"],
                                origin=dict(id=proposal["id"], revision=2), target=self.origin,
                                source="Acta v2"), False)
        self.assertEqual(self.read(self.origin["id"])["links"], [])
        self.store.write("review", dict(edge, version=3, request_id=uid(), state="confirmed"), True)
        old, = self.packet({"id": self.origin["id"]})
        self.assertEqual(old["links"][0]["other"]["id"], proposal["id"])
        self.assertEqual(old["item"]["state"], "confirmed")

    def test_hot_load_history_and_old_decision(self):
        link = self.confirm("links", self.connection())
        old = self.read(self.origin["id"])
        self.assertEqual(old["item"]["body"], "Razón")
        self.assertEqual(old["links"][0]["other"]["id"], self.target["id"])
        self.store.write("catalog", dict(self.patch, request_id=uid(), version=2,
                         concepts=[dict(self.definition, label="Turno")]), True)
        self.store = Knowledge(Memory(self.path, "demo"))
        inverse, = self.read(self.target["id"])["links"]
        self.assertEqual((inverse["id"], inverse["version"], inverse["direction"]), (link["id"], 2, "in"))
        self.assertEqual(inverse["other"]["source"], "Documento v1")
        for params, label in (({}, "Turno"), ({"version": "2"}, "Ventana")):
            self.assertEqual(self.store.read("catalog", params, False)["concepts"][1]["label"], label)
        with self.assertRaises(Conflict):
            self.store.write("items", dict(self.fact, request_id=uid()), False)
        self.memory.review(dict(self.origin, state="withdrawn"))
        self.assertEqual(self.read(self.target["id"])["links"], [])
        with self.assertRaises(Missing):
            self.read(self.origin["id"])

    def test_replay_and_atomic_failure(self):
        link = self.connection()
        for bad in [dict(origin=self.target), dict(target=self.origin), dict(type="invented"),
                    dict(target=dict(self.target, revision=1)), dict(target=dict(id=uid(), revision=2))]:
            with self.assertRaises((ValueError, KeyError, Missing, Conflict)):
                self.store.write("links", dict(link, **bad), False)
        with closing(self.memory.connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM assertion").fetchone()[0], 1)
        first = self.store.write("links", link, False)
        self.assertEqual(Knowledge(self.memory).write("links", link, False), first)
        with self.assertRaises(Conflict):
            self.store.write("links", dict(link, source="different"), False)
        with closing(self.memory.connect()) as db:
            attempts = db.execute("SELECT replay FROM request_attempt WHERE request_id=? ORDER BY rowid",
                                  (link["request_id"],)).fetchall()
            self.assertEqual([r[0] for r in attempts], [0, 1])
            self.assertEqual(db.execute("SELECT count(*) FROM edge").fetchone()[0], 1)
        self.assertEqual(len(self.store.read("pending", {}, True)["items"]), 1)
        self.assertEqual(self.read(self.target["id"])["links"], [])
        self.memory.review(dict(self.origin, state="withdrawn"))
        self.assertEqual(self.store.read("pending", {}, True)["items"], [])
        with self.assertRaises(Missing):
            self.store.write("review", dict(first, state="confirmed", version=2, request_id=uid()), True)

    def test_permissions_and_withdrawal(self):
        for operation, data in [("catalog", self.patch), ("review", self.fact)]:
            with self.assertRaises(PermissionError):
                self.store.write(operation, data, False)
        with self.assertRaises(PermissionError):
            self.store.read("pending", {}, False)
        link = self.confirm("links", self.connection())
        self.store.write("review", dict(link, version=2, request_id=uid(), state="withdrawn"), True)
        self.assertFalse(self.read(self.origin["id"])["links"])
        self.assertFalse(self.read(self.target["id"])["links"])
        self.store.write("review", dict(self.target, version=2, request_id=uid(), state="withdrawn"), True)
        with self.assertRaises(Missing):
            self.read(self.target["id"])

    def test_projects_can_reuse_names(self):
        other = Knowledge(Memory(self.path.parent / "other", "other"))
        other.write("catalog", self.patch, True)
        self.confirm("links", self.connection())
        self.assertEqual(other.read("items", {}, False)["items"], [])
        with self.assertRaises(Missing):
            other.read("items", {"id": self.origin["id"]}, False)

    def test_incompatible_or_executable_changes(self):
        for change in (dict(rule=True), dict(operator="eval"),
                       dict(concepts=[dict(self.definition, properties=[])]),
                       dict(relations=[dict(self.relation, target="decision")]),
                       dict(concepts=[dict(self.definition, description="Otra cosa")]),
                       dict(concepts=[dict(self.definition, properties=[
                           dict(self.definition["properties"][0], primitive="code")])])):
            with self.assertRaises((ValueError, Conflict)):
                self.store.write("catalog", dict(self.patch, version=2, request_id=uid(), **change), True)
        self.assertEqual(self.store.read("catalog", {}, False)["version"], 2)

    def test_strict_attributes_and_compatible_extension(self):
        for values in ({}, {self.prop: False}, {self.prop: " "}, {self.prop: "ok", "extra": 1}):
            with self.assertRaises(ValueError):
                self.store.write("items", dict(self.fact, values=values), False)
        props = self.definition["properties"] + [
            dict(id=p, label=p, primitive=p, required=False) for p in ("integer", "boolean")]
        self.store.write("catalog", dict(self.patch, request_id=uid(), version=2,
                         concepts=[dict(self.definition, properties=props)]), True)
        for val in (True, 1.0, 2**53):
            with self.assertRaises(ValueError):
                self.store.write("items", dict(self.fact, version=3, values={self.prop:"x", "integer":val}), False)
        self.store.write("items", dict(self.fact, version=3, values={
            self.prop:"UTC", "integer":0, "boolean":False}), False)

    def test_concurrent_publication(self):
        def rename(name):
            try:
                self.store.write("catalog", dict(self.patch, version=2, request_id=uid(),
                                 concepts=[dict(self.definition, label=name)]), True)
                return True
            except Conflict:
                return False
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(rename, ["Uno", "Dos"])), 1)
        self.assertEqual(self.store.read("catalog", {}, False)["version"], 3)

    def test_storage_enforces_predicate_and_endpoints(self):
        self.confirm("links", self.connection())
        with closing(self.memory.connect()) as db:
            row = dict(db.execute("SELECT * FROM edge").fetchone())
            for change in [dict(name="unknown"), dict(src_rev=1), dict(dst=row["src"]),
                           dict(src_kind=self.kind), dict(dst_rev=3), dict(version=1),
                           dict(src=uid())]:
                with self.assertRaises(sqlite3.IntegrityError), db:
                    key = uid()
                    db.execute("INSERT INTO assertion VALUES(?,2,'test')", (key,))
                    db.execute("INSERT INTO edge VALUES(?,?,?,?,?,?,?,?,?)",
                               tuple(dict(row, id=key, **change).values()))
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_documented_examples(self):
        raw = Path(__file__).with_name("CONTRACT.md").read_text()
        examples = [json.loads(part.split("```")[0]) for part in raw.split("```json")[1:]]
        demo = Knowledge(Memory(self.path.parent / "example", "demo"))
        self.assertEqual(demo.write("catalog", examples[0], True)["version"], 2)
        self.assertEqual(demo.write("items", examples[1], False)["state"], "pending")
