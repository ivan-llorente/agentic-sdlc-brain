"""Declared outbound references on attested observations, including late arrivals."""
import ast
from contextlib import closing
from pathlib import Path
import tempfile
import unittest

from batch_domain import Rejection
from catalog_adapter import profile
from knowledge import Knowledge, Missing
from memory import Conflict, Memory
from reference_application import read
from test_keys import kind, uid
from test_profiles import reference, single
from test_readings import grant, scan


def schema():
    event = dict(kind("event", ["area", "code"], True), names="name", origin="derived")
    event["properties"].append(dict(id="name", primitive="string", required=True, label="Name"))
    case = dict(kind("usecase", ["area", "name"], True), origin="derived", references=[
        dict(reference("emits", ["event"], "many"), within=["area"]),
        reference("declared", ["event"], "one", "key"),
        reference("pin", ["event"], "one", "revision"),
        reference("related", [], "one", "work"),
        reference("inventory", ["inventory"], "one", "key"),
        reference("term", ["term"], "one", "name")])
    return [case, event, single(), dict(kind("term", ["name"]), names="name")]


def event(name):
    return dict(type="event", name=name)


class Independent(unittest.TestCase):
    def test_isolation(self):
        for file in ("reference_domain", "reference_application"):
            tree = ast.parse(Path(__file__).with_name(file + ".py").read_text())
            for node in ast.walk(tree):
                self.assertNotIsInstance(node, ast.Import)
                if isinstance(node, ast.ImportFrom):
                    self.assertIn(node.module, {"dataclasses", "typing", "catalog_domain", "key_domain",
                                                "reference_domain", "batch_domain"})

    def test_visibility_precedes_ambiguity_and_missing_is_indistinguishable(self):
        class View:
            allowed = True
            results = []

            def source(self, subject):
                if self.allowed:
                    return dict(id=subject, version=2, type="usecase", values=dict(area="A", name="Run", repo="r"),
                                references=dict(emits=[event("OK")]))

            def profiles(self, version): return {x["id"]: profile(x) for x in schema()}
            def visible(self, pointer): return self.results

        view = View()
        missing = read("case", view)
        a = dict(id="1", revision=2, type="event", source="First", changed="today",
                 values=dict(area="A", name="OK", code="X", repo="r"))
        view.results = [a]
        self.assertEqual(read("case", view)["references"][0]["target"]["id"], "1")
        view.results = [a, dict(a, id="2")]
        ambiguous = read("case", view)["references"][0]
        self.assertEqual(ambiguous["status"], "ambiguous")
        self.assertNotIn("target", ambiguous)
        view.results = []
        self.assertEqual(read("case", view), missing)
        view.allowed = False
        self.assertIsNone(read("case", view))


class References(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.memory = Memory(self.root / "db", "fixture")
        self.store = Knowledge(self.memory)
        self.publish(*schema())

    def publish(self, *definitions, version=1):
        self.store.write("catalog", dict(request_id=uid(), version=version, concepts=list(definitions),
                                         relations=[], source="profile"), True)

    def send(self, body):
        return self.store.write("batches", body, False, producer_token=grant(self.root, "fixture", body))

    def case(self, refs, generation=0, keys="A"):
        body = scan(keys, generation, name="usecase")
        for item in body["items"]:
            item["references"] = refs
            item["values"]["area"] = "Editor"
        return body

    def events(self, codes, generation=0, repo="org/web", name="Saved", area="Editor"):
        body = scan(codes, generation, repository=repo, name="event")
        for item in body["items"]:
            item["values"].update(area=area, code=item["title"], name=name)
        self.send(body)

    def get(self, kind="usecase", **key):
        return self.store.get(dict(type=kind, repository="org/web", key=key or dict(name="A", area="Editor")))["item"]

    def refs(self, subject=None):
        return self.store.read("references", dict(id=subject or self.get()["id"]), False)

    def test_late_arrival_order_scope_ambiguity_and_withdrawal(self):
        wanted = [event("Later"), event("Saved"), event("Saved")]
        body = self.case(dict(related=dict(system="tracker", id="x1"), emits=wanted))
        receipt = self.send(body)
        original = self.refs()
        self.assertEqual(original["origin"]["reading"], receipt["receipt"]["id"])
        self.assertEqual([r["literal"] for r in original["references"][:3]], wanted)
        self.assertEqual([r["position"] for r in original["references"]], [1, 2, 3, 1])
        self.assertEqual(original["references"][-1]["status"], "external")
        self.events("H", repo="org/docs")
        self.events("K", area="Viewer")
        self.assertEqual(self.refs(), original)
        self.events("X", 1)
        self.assertEqual([r["status"] for r in self.refs()["references"]],
                         ["unresolved", "resolved", "resolved", "external"])
        self.events("XY", 2)
        self.store = Knowledge(self.memory)
        self.assertEqual(self.refs()["references"][1]["status"], "ambiguous")
        self.events("", 3)
        self.assertEqual(self.refs(), original)
        self.assertEqual(self.send(body), dict(receipt, replayed=True))

    def test_symbolic_key_follows_reoccupant_but_pin_does_not(self):
        self.events("X")
        key = dict(area="Editor", code="X")
        old = self.get("event", **key)
        pin = dict(type="event", id=old["id"], revision=old["revision"])
        self.send(self.case(dict(pin=pin, declared=dict(type="event", key=key))))
        self.assertEqual([r["status"] for r in self.refs()["references"]], ["resolved"] * 2)
        self.events("X", 1)
        self.assertEqual([r["status"] for r in self.refs()["references"]], ["resolved", "unresolved"])
        self.events("", 2)
        self.assertEqual([r["status"] for r in self.refs()["references"]], ["unresolved"] * 2)
        self.events("X", 3)
        live, prior = self.refs()["references"]
        self.assertNotEqual(live["target"]["id"], old["id"])
        self.assertEqual(prior["literal"], pin)
        self.assertNotIn("target", prior)

    def test_invalid_second_observation_never_replaces(self):
        self.send(self.case(dict(emits=[event("Saved")])))
        before = self.refs()
        for bad in (None, [], {"extra": []}, dict(emits={}), dict(emits=[{"type": "term", "name": "Hi"}]),
                    dict(emits=[dict(event("A"), repository="r")]), dict(emits=[event("A")] * 129),
                    dict(emits=[event("token=private")]), dict(inventory=dict(type="inventory", key={})),
                    dict(declared=dict(type="event", key={"area": "A"})),
                    dict(pin=dict(type="event", id=uid(), revision=True)), dict(related=dict(id="X"))):
            body = self.case({}, 1, "BC")
            body["items"][1]["references"] = bad
            with self.subTest(bad=bad), self.assertRaises(Rejection) as raised:
                self.send(body)
            self.assertEqual(raised.exception.position, 2)
            self.assertEqual(self.refs(), before)
            self.assertIsNone(self.get(name="B", area="Editor"))
        with closing(self.memory.connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM code_reading").fetchone()[0], 1)
            self.assertEqual(list(db.execute("PRAGMA foreign_key_check")), [])

    def test_catalog_versions_and_removal_of_pointers(self):
        self.send(self.case(dict(emits=[event("Saved")])))
        source = self.get()["id"]
        before = self.refs()
        case = schema()[0]
        with self.assertRaises(Conflict):
            self.publish({k:v for k,v in case.items() if k != "references"}, version=2)
        self.publish(dict(case, label="New label"), version=2)
        self.assertEqual(self.refs(), before)
        body = self.case({}, 1)
        body["version"] = 3
        self.send(body)
        self.assertEqual(self.refs(source)["references"], [])
        self.send(dict(self.case({}, 2, ""), version=3))
        with self.assertRaises(Missing):
            self.refs(source)
        with closing(self.memory.connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reading_references").fetchone()[0], 1)

    def test_same_repository_and_key_in_another_project(self):
        self.send(self.case(dict(emits=[event("Saved")])))
        first = self.store
        self.store = Knowledge(Memory(self.root / "second-db", "fixture"))
        self.publish(*schema())
        self.events("X")
        self.send(self.case(dict(emits=[event("Saved")])))
        self.assertEqual(self.refs()["references"][0]["status"], "resolved")
        second = self.get()["id"]
        self.store = first
        self.assertEqual(self.refs()["references"][0]["status"], "unresolved")
        with self.assertRaises(Missing):
            self.refs(second)

    def test_organization_and_singleton_targets(self):
        self.send(self.case(dict(term=dict(type="term", name="Save"), inventory=dict(type="inventory", single=True))))
        for kind, values in (("term", dict(name="Save")), ("inventory", dict(repo="org/web"))):
            obj = self.store.write("items", dict(type=kind, values=values, source="docs", title="A",
                                                 version=2, request_id=uid()), False)
            self.store.write("review", dict(id=obj["id"], revision=1, state="confirmed",
                                            version=2, request_id=uid()), True)
        inv, term = self.refs()["references"]
        self.assertIsNone(term["repository"])
        self.assertEqual((inv["status"], term["status"]), ("resolved", "resolved"))

    def test_no_blind_approval(self):
        body = self.case(dict(emits=[event("Saved")]))
        body.pop("snapshot")
        with self.assertRaises(Rejection):
            self.store.write("batches", body, False)

    def test_invalid_context_declarations(self):
        for field in [dict(reference(targets=["event"]), within=["repo"]),
                      dict(reference(targets=["event"]), within=["missing"]),
                      reference(targets=["event"], by="work")]:
            with self.assertRaises(ValueError):
                self.publish(dict(kind("extra", ["name"], True), references=[field]), version=2)
