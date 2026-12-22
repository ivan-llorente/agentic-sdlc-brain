"""Domain examples with no store, provisioned grants or network."""
import unittest

from discovery_domain import discover
from task_plan import CoverageGap


class PracticeRoutes(unittest.TestCase):
    def setUp(self):
        self.catalog = dict(version=2, concepts=[dict(id="operation"), dict(id="decision")],
                            relations=[dict(id="governs", origin="decision", target="operation")])
        self.profile = [dict(id="design", requirements=[["rule", ["api"], "API changed"]],
                             reads=[dict(need="rule", root="operation", via="governs",
                                         direction="in", type="decision")])]
        self.root = dict(id="op", revision=3, state="confirmed", type="operation", source="api")
        self.item = dict(id="a", revision=2, state="confirmed", type="decision",
                         source="record", body="Preserve the contract")
        self.edge = dict(src="a", src_rev=2, dst="op", dst_rev=3, direction="in",
                         state="confirmed", revision=1, type="governs", source="link",
                         other=self.item)

    def resolve(self, *links):
        return discover(["api"], self.profile, self.catalog,
                        [dict(item=self.root, links=links)], None)

    def test_link(self):
        record, = self.resolve(self.edge)
        self.assertEqual(record["body"], self.item["body"])

    def test_stale_endpoint(self):
        with self.assertRaises(CoverageGap):
            self.resolve(dict(self.edge, dst_rev=2))

    def test_two_valid_paths(self):
        other = dict(self.item, id="b", source="second")
        with self.assertRaises(CoverageGap):
            self.resolve(self.edge, dict(self.edge, src="b", other=other))

    def test_bad_condition_cannot_silently_drop_an_obligation(self):
        self.profile[0]["requirements"].append(["extra", "api", "Also required"])
        with self.assertRaises(CoverageGap):
            self.resolve(self.edge)
