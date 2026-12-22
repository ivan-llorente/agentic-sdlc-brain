"""Pure examples and an in-memory implementation of the location port."""
import ast
from pathlib import Path
import unittest

from identity_application import propose, verify_confirmation
from identity_domain import Basis, ContinuityConflict, Location, LocationHistory, Move, TimeCut, require_observed


class ExampleStore:
    def __init__(self):
        self.basis = Basis("one", 2, "one")
        self.proposals = []

    def occupants(self, kind, values):
        return [(self.basis, None)] if kind == "service" and values == {"alias": "a"} else []

    def stage(self, proposal, basis, move):
        self.proposals.append((proposal, basis, move))


class Identity(unittest.TestCase):
    def test_two_dates_and_withdrawal(self):
        first = Location("one", 2, "alias", "a", "initial", "01", "02", "review")
        last = Location("move", 2, "alias", "b", "later", "08", "13", "review")
        history = LocationHistory("one", (first, last))
        self.assertEqual(history.resolve(TimeCut("09", "09")), first)
        self.assertTrue(TimeCut("09", "12").disputed("08", "12", "13"))
        self.assertEqual(history.resolve(TimeCut("09", "13")), last)
        self.assertEqual(history.resolve(TimeCut("07")), first)
        with self.assertRaises(ContinuityConflict):
            LocationHistory("one", history.entries, True).resolve(TimeCut("09", "09"))

    def test_other_subject_took_the_address_before_review(self):
        store = ExampleStore()
        change = Move("service", {"alias": "a"}, "alias", "b", "08")
        propose(store, "proposal", change, "12")
        _, basis, candidate = store.proposals[0]
        verify_confirmation(store, basis, candidate, "13")
        store.basis = Basis("other", 2, "other")
        with self.assertRaises(ContinuityConflict):
            verify_confirmation(store, basis, candidate, "13")

    def test_observation_at_the_boundary(self):
        require_observed("08", "08")
        with self.assertRaises(ValueError):
            require_observed("09", "08")

    def test_dependency_direction(self):
        for module, allowed in [("identity_domain", {"typing", "dataclasses"}),
                                ("identity_application", {"identity_domain", "typing"})]:
            tree = ast.parse(Path(__file__).with_name(module + ".py").read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    self.assertTrue({n.name for n in node.names} <= allowed)
                if isinstance(node, ast.ImportFrom):
                    self.assertIn(node.module, allowed)
