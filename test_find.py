"""One query across the project's current catalog. No target lookup is needed."""
import ast
from contextlib import closing
from pathlib import Path
import unittest

from catalog_domain import TypeProfile
from find_application import read
from find_domain import Condition, Kind, Query
from key_domain import Component
from knowledge import Knowledge
from test_keys import kind, uid
from test_references import event
import test_locations
import test_references


class SelectionRules(unittest.TestCase):
    def test_domain_and_use_case_do_not_depend_on_storage(self):
        for file in ("find_domain.py", "find_application.py"):
            code = Path(__file__).with_name(file).read_text()
            for node in ast.walk(ast.parse(code)):
                self.assertNotIsInstance(node, ast.Import)
                if isinstance(node, ast.ImportFrom):
                    self.assertIn(node.module, {"dataclasses", "typing", "key_domain", "catalog_domain",
                                                "batch_domain", "reference_domain", "find_domain"})

    def test_unknown_versus_false_and_first_additional_match(self):
        class View:
            def visible(self, types):
                for i, values in enumerate([{}, {"flag": False}, {"flag": True}, {"flag": False}]):
                    yield dict(id=str(i), revision=2, source="doc", title="Example", type="case",
                               version=1, values=values)
                raise AssertionError("read past first surplus match")

        profile = TypeProfile(None, None, None, (), frozenset({"flag"}), frozenset())
        query = Query(("case",), (), (Condition("flag", "is_not", True),), None, 1)
        result = read(query, View(), {"case": Kind(profile, dict(flag=Component("flag", "boolean")))})
        self.assertTrue(result["more"])
        self.assertEqual([x["id"] for x in result["items"]], ["1"])


class Find(unittest.TestCase):
    def setUp(self):
        self.c = test_references.References()
        self.c.setUp()
        self.addCleanup(self.c.doCleanups)
        self.store = self.c.store

    def find(self, **args):
        return self.store.find(dict({"types": ["usecase"]}, **args))

    def names(self, **args):
        return sorted(x["title"] for x in self.find(**args)["items"])

    def test_filter_by_literal_without_inventing_a_target(self):
        saved = event("Saved")
        self.c.send(self.c.case(dict(emits=[event("Later"), saved, saved])))
        query = dict(repositories=["org/web"], where=[dict(field="emits", holds=saved),
                     {"field":"area", "is":"Editor"}, dict(field="pin", not_set=True)])
        initial = self.find(**query)
        item, = initial["items"]
        self.assertEqual(item["repository"], "org/web")
        self.assertEqual(item["key"], dict(area="Editor", name="A"))
        self.assertEqual((item["source"], item["producer"], item["source_revision"]), ("API @ c1", "index", "c1"))
        self.assertEqual([r["position"] for r in item["declarations"]], [1,2,3])
        self.assertTrue(all(r["context"] == {"area":"Editor"} and "target" not in r for r in item["declarations"]))
        self.assertFalse(self.find(where=[dict(field="emits", holds=event("saved"))])["items"])
        for generation, codes, status in [(0, "X", "resolved"), (1, "XY", "ambiguous"), (2, "", "unresolved")]:
            self.c.events(codes, generation)
            self.assertEqual(self.find(**query), initial)
            self.assertEqual(self.c.refs()["references"][1]["status"], status)
        self.c.send(self.c.case({}, generation=1, keys=""))
        self.assertFalse(self.find(**query)["items"])

    def test_any_field_none_and_missing_are_distinct(self):
        body = self.c.case(dict(emits=[event("Saved")]), keys="ABCD")
        body["items"][1]["references"] = dict(declared=dict(type="event", key=dict(code="x", area="Editor")))
        body["items"][2]["references"] = dict(emits=[])
        body["items"][3]["references"] = dict(term=dict(type="term", name="Saved"))
        self.c.send(body)
        self.c.events("Q")
        self.assertEqual(self.names(about=dict(type="event")), ["A","B"])
        self.assertEqual(self.names(about=dict(type="event", literal=event("Saved"), or_none=True)), ["A","C","D"])
        self.assertEqual(self.names(about=dict(type="event", literal=body["items"][1]["references"]["declared"])), ["B"])
        self.assertEqual(self.names(types=["event","usecase"], about=dict(type="event", none=True)), ["C","D"])
        self.assertEqual(self.names(where=[dict(field="emits", set=True)]), ["A"])
        self.assertEqual(self.names(types=["event","usecase"], where=[dict(field="emits", not_set=True)]), ["B","C","D"])

    def test_multi_scope_union_order_limits_and_no_writes(self):
        self.c.send(self.c.case({}, keys="AB"))
        self.c.events("N")
        self.c.events("S", repo="org/docs")
        self.c.events("S", repo="org/third")
        with closing(self.c.memory.connect()) as db:
            before = list(db.iterdump())
        query = dict(types=["usecase","event"], repositories=["org/docs","org/web"])
        self.assertEqual(self.names(**query), ["A","B","N","S"])
        self.assertEqual(self.names(types=["usecase","event"]), ["A","B","N","S","S"])
        all_four = self.find(limit=4, **query)
        self.assertFalse(all_four["more"])
        limited = self.find(limit=2, **query)
        self.assertTrue(limited["more"])
        self.assertEqual(limited["items"], all_four["items"][:2])
        self.store = Knowledge(self.c.memory)
        self.assertEqual(self.find(limit=2, **query), limited)
        with closing(self.c.memory.connect()) as db:
            self.assertEqual(list(db.iterdump()), before)

    def test_catalog_extension_without_code_changes_and_scope(self):
        name = "x" + uid()
        definition = kind(name, ["term"])
        definition["properties"].extend(dict(id=k, primitive=t, label=k, required=False)
                                        for k,t in (("cost","integer"), ("done","boolean")))
        self.c.publish(definition, version=2)
        for word, fields in [("A",{"cost":0, "done":False}), ("B",{}), ("C",{"done":True})]:
            obj = self.store.write("items", dict(type=name, values=dict(term=word, **fields),
                title=word, version=3, request_id=uid(), source="test"), False)
            if word == "C":
                continue
            self.store.write("review", dict(id=obj["id"], state="confirmed", revision=1, version=3,
                                             request_id=uid()), True)
        query = dict(types=[name])
        self.assertEqual(self.names(**query), ["A","B"])
        self.assertFalse(self.names(**query, repositories=["org/web"]))
        self.assertEqual(self.names(**query, where=[dict(field="done", is_not=True)]), ["A"])
        self.assertEqual(self.names(**query, where=[{"field":"cost","is":0},dict(field="done", set=True)]), ["A"])
        self.assertEqual(self.names(**query, where=[dict(field="done", not_set=True)]), ["B"])
        for field, value in [("done",0), ("cost",True), ("cost",0.0), ("cost",2**53)]:
            with self.assertRaises(ValueError):
                self.find(**query, where=[{"field":field, "is":value}])

    def test_reject_invalid_selectors_even_on_empty_population(self):
        cases = [dict(types=[]),dict(types=["term","typo"]),dict(repositories=[]),
                 dict(types=["term","term"]),dict(repositories=[""]),dict(repositories=["x","x"]),
                 dict(about=dict(type="unknown")),dict(about=dict(type="event", or_none=True)),
                 dict(about=dict(type="event", none=True, literal=event("X"))),
                 dict(about=dict(type="event", literal=dict(type="event", key=dict(code="X")))),
                 dict(about=dict(type="event", literal=dict(type="event", single=True))),
                 dict(about=dict(type="event", literal=dict(type="event", id=uid(), revision=False))),
                 dict(unknown=3),dict(where={}),dict(where=[dict(field="name", is_not="A", set=True)])]
        cases += [dict(limit=n) for n in (False,0,1.0,101)]
        cases += [dict(where=[c]) for c in [dict(field="name"),dict(field="emits",holds="A"),
                 dict(field="pin",holds=event("X")),dict(field="name",set=1),
                 dict(field="typo",not_set=True),dict(field="emits",holds={"type":"event","name":"X","x":1})]]
        for query in cases:
            with self.subTest(query=query), self.assertRaises(ValueError):
                self.find(**query)

    def test_current_location_and_its_source(self):
        c = test_locations.LocationsTest()
        c.setUp()
        self.addCleanup(c.doCleanups)
        c.example.confirm("items", c.fact)
        c.stamp = test_locations.day(12)
        move = c.store.write("moves", c.move, False)
        query = dict(types=[c.example.kind], where=[{"field":c.prop,"is":"GMT"}])
        self.assertEqual(c.store.find(query)["items"], [])
        c.review(move)
        item, = c.store.find(query)["items"]
        self.assertEqual(item["location"]["source"], c.move["source"])
        self.assertEqual(item["values"][c.prop], "GMT")
