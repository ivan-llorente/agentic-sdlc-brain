import unittest
from task_plan import CoverageGap, Requirement, Offer, plan
from task_delivery import deliver


class TaskPlan(unittest.TestCase):
    def setUp(self):
        self.rules = [Requirement("scope", frozenset({"design"}), "scope of work"),
                      Requirement("impact", frozenset({"design","data"}), "data touched")]
        self.offers = [Offer("scope","note","A"), Offer("impact","note","B","part")]
        self.rows = [("note","A","ref-a","first"), ("note","B","ref-b","second"),
                     ("note","C","ref-c","distractor")]

    def test_select_and_extend(self):
        one = plan(["design"], self.rules, self.offers)
        self.assertEqual([r.offer.title for r in one], ["A"])
        both = plan(["data","design"], self.rules, self.offers)
        self.assertEqual(both, plan(["design","data"], self.rules[::-1], self.offers[::-1]))
        self.assertEqual([r["body"] for r in deliver(both, self.rows, lambda *_: "sec")],
                         ["sec","first"])
        extra = Offer("scope","other","D")
        self.assertEqual(plan(["design"],self.rules,[extra])[0].offer,extra)

    def test_fail_closed(self):
        for signals, catalog in [([],self.offers),(["design","data"],self.offers[:1]),
                                 (["design"],self.offers*2)]:
            with self.assertRaises(CoverageGap):
                plan(signals,self.rules,catalog)
        reads = plan(["design","data"],self.rules,self.offers)
        for rows in [self.rows[1:], self.rows*2, self.rows]:
            with self.assertRaises(CoverageGap):
                deliver(reads, rows, lambda *_:"invented")

    def test_multiple_reasons_one_read(self):
        rule = Requirement("scope",frozenset({"data"}),"also data")
        selected = plan(["design","data"], [self.rules[0],rule],self.offers)
        self.assertEqual(selected[0].reasons,("also data","scope of work"))
