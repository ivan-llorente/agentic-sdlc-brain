"""Directed impact, independent of how each kind is called in a particular project."""
import ast
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

import around_application
from around_domain import Query, Edge, TooBroad, walk
from knowledge import Knowledge, Missing
from memory import Memory
from task_context import context
import test_references as fixture


def uid():
    return str(uuid4())


class PureReads(unittest.TestCase):
    def test_isolation(self):
        for name in ("around_domain.py", "around_application.py"):
            code = Path(__file__).with_name(name).read_text()
            for node in ast.walk(ast.parse(code)):
                self.assertNotIsInstance(node, ast.Import)
                if isinstance(node, ast.ImportFrom):
                    self.assertIn(node.module, {"typing", "dataclasses", "around_domain"})

    def test_identity_limits_and_shortest_distance(self):
        def read(n, repeat):
            edges = [Edge((i,), "start", str(i % repeat), "field", {}) for i in range(n)]
            return walk(Query("start", 1, "both", ()), lambda *_: edges)
        self.assertEqual(len(read(127, 127)[0]), 128)
        self.assertEqual(len(read(256, 1)[1]), 256)
        with self.assertRaises(TooBroad):
            read(128, 128)
        with self.assertRaises(TooBroad):
            read(257, 1)

    def test_missing_end_cannot_leak_even_if_port_changes(self):
        class View:
            def item(self, subject):
                return {"id": subject} if subject == "origin" else None

            def adjacent(self, node, direction):
                return [Edge(("A",), "origin", "hidden", "field", {})]
        catalog = dict(version=1, relations=[dict(id="field")], concepts=[])
        for start in ("origin", "hidden"):
            self.assertIsNone(around_application.read(Query(start, 1, "both", ()), View(), catalog))


class Impact(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.memory = Memory(Path(tmp.name) / "db", "fixture")
        self.store = Knowledge(self.memory)
        self.kind, self.field, self.other = ("x" + uuid4().hex for _ in range(3))
        rel = dict(origin=self.kind, target=self.kind, description="Directed",
                   label="requires", inverse="enables")
        self.store.write("catalog", dict(request_id=uid(), version=1, source="model",
            concepts=[dict(id=self.kind, properties=[], label="Node", description="Node")],
            relations=[dict(rel,id=self.field), dict(rel,id=self.other)]), True)
        self.a, self.b, self.c, self.d = [self.confirm("items", type=self.kind, title=title, values={})
                                        for title in ("Draft", "Account", "Access", "Draft")]

    def review(self, obj, state):
        result = self.store.write("review", dict(version=2, request_id=uid(), state=state,
                                                  id=obj["id"], revision=obj["revision"]), True)
        return dict(id=result["id"], revision=result["revision"])

    def confirm(self, path, **data):
        result = self.store.write(path, dict(version=2, request_id=uid(), source="evidence", **data), False)
        return self.review(result, "confirmed")

    def connect(self, a, b, field=None):
        return self.confirm("links", type=field or self.field, origin=a, target=b)

    def read(self, origin, **query):
        return self.store.read("around", dict(id=origin["id"], **query), False)

    def test_indirect_impact_in_and_out_task_stays_short(self):
        edge = self.connect(self.a, self.b)
        self.connect(self.b, self.c)
        task = {"subjects": [dict(id=self.a["id"])]}
        snapshot = context(self.memory, task)["snapshot"]
        result = self.read(self.a)
        self.assertEqual([x["id"] for x in result["items"]], [self.a["id"], self.b["id"]])
        self.assertEqual(result["steps"][0]["link"]["id"], edge["id"])
        for start, direction, end in ((self.a,"out",self.c),(self.c,"in",self.a)):
            result = self.read(start, depth="2", direction=direction)
            self.assertEqual([x["distance"] for x in result["items"]], [0,1,2])
            self.assertEqual(result["items"][-1]["id"], end["id"])
            self.assertEqual([e["direction"] for e in result["steps"]], [direction]*2)
            self.assertEqual({e["link"]["source"] for e in result["steps"]}, {"evidence"})
        self.assertEqual(result["steps"][-1]["origin"], self.a["id"])
        self.assertEqual(result["steps"][-1]["target"], self.b["id"])
        self.assertEqual(context(self.memory, task, snapshot)["depth"], 1)
        self.review(edge, "withdrawn")
        self.assertEqual(self.read(self.a, depth="3")["steps"], [])
        self.assertEqual(len(self.read(self.c, depth="3")["items"]), 2)

    def test_cycles_and_field_at_each_hop(self):
        self.connect(self.a, self.b)
        self.connect(self.b, self.c, self.other)
        self.connect(self.c, self.a)
        self.connect(self.c, self.d)
        two = self.read(self.a, depth="2", direction="out")
        self.assertEqual([item["distance"] for item in two["items"]], [0,1,2])
        three = self.read(self.a, depth="3", direction="out")
        self.assertEqual([item["distance"] for item in three["items"]], [0,1,2,3])
        self.assertEqual(len(three["steps"]),4)
        both = self.read(self.a, depth="3", fields=self.field+","+self.other)
        self.assertEqual([row["distance"] for row in both["items"]], [0,1,1,2])
        self.assertEqual(len(both["steps"]),4)
        self.assertEqual(len(self.read(self.a, depth="3", fields=self.field, direction="out")["steps"]), 1)
        self.assertEqual(self.read(self.a, fields=self.other)["steps"], [])

    def test_reject_invalid_request_and_unknown_fields(self):
        for data in [dict(depth=d) for d in ("0", "4", "", "2.0", "02", 1, True)] + [
                dict(direction=""), dict(direction="all"), dict(fields=""), dict(fields="bad"),
                dict(fields=self.field+","+self.field), dict(foo=1), dict(fields=self.field+",")]:
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.read(self.a, **data)
        with self.assertRaises(ValueError):
            self.read(dict(id="not-a-key"))
        with self.assertRaises(Missing):
            self.read(dict(id=uid()))

    def test_withdrawn_subject_not_reachable(self):
        self.connect(self.a, self.b)
        self.review(self.b, "withdrawn")
        self.assertEqual(self.read(self.a)["steps"], [])
        with self.assertRaises(Missing):
            self.read(self.b)


class ReadingImpact(unittest.TestCase):
    def setUp(self):
        self.c = fixture.References()
        self.c.setUp()
        self.addCleanup(self.c.doCleanups)

    def read(self, subject=None, **data):
        return self.c.store.read("around", dict(id=subject or self.c.get()["id"], **data), False)

    def test_scoped_reverse_ambiguous_and_retired(self):
        wanted = [fixture.event("Later"),fixture.event("Saved"),fixture.event("Saved")]
        self.c.send(self.c.case(dict(emits=wanted)))
        self.assertEqual([s["reference"]["position"] for s in self.read()["steps"]], [1,2,3])
        self.c.events("V",area="Viewer")
        other = self.c.get("event", area="Viewer",code="V")["id"]
        self.assertEqual(self.read(other)["steps"], [])
        self.c.events("X",1)
        target = self.c.get("event",area="Editor",code="X")["id"]
        incoming = self.read(target,direction="in")
        self.assertEqual(len(incoming["steps"]),2)
        self.assertEqual(len(incoming["items"]),2)
        self.assertEqual(incoming["items"][1]["producer"],"index")
        self.assertEqual([s["reference"]["position"] for s in incoming["steps"]], [2,3])
        self.c.events("XY",2)
        self.assertEqual(self.read(target,direction="in")["steps"],[])
        self.assertEqual([s["reference"]["status"] for s in self.read()["steps"]],
                         ["unresolved","ambiguous","ambiguous"])
        self.c.events("",3)
        self.assertEqual(len(self.read()["items"]),1)

    def test_work_is_an_external_pivot_in_both_only(self):
        work = dict(system="tasks", id="1")
        body = self.c.case(dict(related=work),keys="ABC")
        body["items"][2]["references"] = dict(related=dict(work,system="elsewhere"))
        self.c.send(body)
        other = self.c.case(dict(related=work),keys="D")
        other["repository"] = other["items"][0]["values"]["repo"] = "org/other"
        self.c.send(other)
        self.assertEqual(len(self.read()["items"]),1)
        self.assertEqual(len(self.read(depth="3",direction="out")["items"]),1)
        self.assertEqual(len(self.read(depth="3",direction="in")["steps"]),0)
        both = self.read(depth="2")
        self.assertEqual([s["direction"] for s in both["steps"]],["out","in"])
        self.assertEqual([(i["title"],i["distance"]) for i in both["items"]],[("A",0),("B",2)])
        self.assertTrue(all(s["reference"]["literal"] == work for s in both["steps"]))
        self.assertEqual(self.read(depth="2",fields="emits")["steps"],[])

    def test_pins_never_follow_new_occupant(self):
        self.c.events("A")
        key = dict(area="Editor",code="A")
        item = self.c.get("event",**key)
        self.c.send(self.c.case(dict(pin=dict(type="event",id=item["id"],revision=item["revision"]),
                                    declared=dict(type="event",key=key))))
        self.assertEqual(len(self.read()["steps"]),2)
        self.c.events("",1)
        self.c.events("A",2)
        result = self.read(self.c.get("event",**key)["id"],direction="in")
        self.assertEqual([step["field"] for step in result["steps"]],["declared"])
        self.assertEqual(self.read(fields="pin")["steps"][0]["reference"]["status"],"unresolved")
