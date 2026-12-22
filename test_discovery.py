"""Integration with a real, temporary catalog. No network or operational credentials."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

import discovery_adapter
from discovery_adapter import restricted_discovery
from context_adapter import ContextGrants
from context_domain import Denied
from knowledge import Knowledge
from memory import Memory, Conflict


def practice(predicate="governs", name="architecture", need="constraint"):
    return dict(id=name, requirements=[[need,["design"],"Changed operation"]],
                reads=[dict(need=need,root="operation",via=predicate,direction="in",
                            type="decision",format="ADR")])


class Discovery(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.memory=Memory(Path(tmp.name)/"db","example")
        self.store=Knowledge(self.memory)
        self.grants=ContextGrants(self.memory)
        properties=[dict(id=k,label=k,required=True,primitive="string") for k in ("repo","path")]
        concept=dict(id="operation",label="Operation",description="API",properties=properties)
        relations=[dict(id=k,origin="decision",target="operation",label=k,inverse="inverse",
                        description="Policy") for k in ("governs","explains")]
        note=dict(id="guidance",label="Note",description="Guidance",properties=[
            dict(id="rule",label="Rule",required=True,primitive="string")])
        relations.append(dict(id="requires",origin="operation",target="guidance",label="requires",
                              inverse="needed by",description="Example"))
        self.store.write("catalog",dict(request_id="catalog",version=1,source="example",
                         concepts=[concept,note],relations=relations),True)
        self.subject=dict(type="operation",values=dict(repo="catalog",path="/entries"))
        self.root=self.confirm("items",title="List",**self.subject)
        self.policy=[practice()]
        self.links=[]
        self.neighbors=[]
        self.add("First")

    def confirm(self,resource,**fields):
        pending=self.store.write(resource,dict(version=2,request_id=str(uuid4()),source="contract",
                                 **fields),False)
        item=self.store.write("review",dict(pending,version=2,request_id=str(uuid4()),
                              state="confirmed"),True)
        return dict(id=item["id"],revision=item["revision"])

    def add(self,text,relation="governs",target=None,kind="ADR"):
        p=self.memory.propose(dict(kind=kind,title="Same title",body=text,source="ref-"+text),"cli")
        self.memory.review(dict(p,state="confirmed"))
        decision=dict(id=p["id"],revision=2)
        self.neighbors.append(decision)
        self.links.append(self.confirm("links",type=relation,origin=decision,target=target or self.root))
        self.token=self.grants.issue(self.subject,self.root,links=self.links,neighbors=self.neighbors)

    def call(self,stamp=None):
        return restricted_discovery(self.memory,self.grants,self.token,self.subject,
                                    ["design"],self.policy,stamp)

    def read(self):
        first=self.call()
        self.assertEqual(list(first),["snapshot"])
        return self.call(first["snapshot"])

    def test_scoped_discovery(self):
        other=self.confirm("items",title="List",type="operation",values=dict(repo="other",path="/entries"))
        self.add("Wrong scope",target=other)
        self.add("Different format",kind="PDR")
        self.add("Different relation","explains")
        item,=self.read()["evidence"]
        self.assertEqual((item["body"],item["source"]),("First","ref-First"))
        self.assertEqual(item["trace"]["relation"],"governs")
        self.assertEqual(item["trace"]["direction"],"in")
        self.assertEqual(item["trace"]["version"],2)
        trace=item["trace"]
        self.assertEqual((trace["root_source"],trace["root_revision"]),("contract",self.root["revision"]))
        self.assertEqual((trace["relation_source"],trace["relation_revision"]),
                         ("contract",self.links[0]["revision"]))
        self.assertEqual((trace["catalog"],trace["practices"]),(2,["architecture"]))

    def test_new_practice_and_source_without_code_change(self):
        self.policy.append(practice("explains","operations","rationale"))
        self.assertEqual(self.read(),{"status":"abstain"})
        self.add("New","explains")
        self.assertEqual([x["body"] for x in self.read()["evidence"]],["First","New"])

    def test_ambiguity(self):
        self.add("Second")
        self.assertEqual(self.read(),{"status":"abstain"})

    def test_out_of_scope_link_does_not_change_packet(self):
        token=self.token
        before=self.read()
        self.assertEqual(before["status"],"verified")
        self.add("Hidden")
        self.token=token
        self.assertEqual(self.read(),before)

    def test_missing_neighbor_permission(self):
        self.token=self.grants.issue(self.subject,self.root,links=self.links)
        self.assertEqual(self.read(),{"status":"abstain"})

    def test_withdrawal_and_new_source(self):
        prior=self.call()["snapshot"]
        self.memory.review(dict(self.neighbors[0],state="withdrawn"))
        with self.assertRaises(Conflict):
            self.call(prior)
        self.assertEqual(self.read(),{"status":"abstain"})
        self.add("Replacement")
        self.assertEqual(self.read()["evidence"][0]["body"],"Replacement")

    def test_wrong_direction_and_unknown_relation(self):
        for change in (dict(direction="out"),dict(via="missing"),dict(type="missing")):
            self.policy=[practice()]
            self.policy[0]["reads"][0].update(change)
            self.assertEqual(self.read(),{"status":"abstain"})

    def test_late_revocation(self):
        prior=self.call()["snapshot"]
        original=discovery_adapter.snapshot
        def withdraw(*a):
            packet=original(*a)
            self.grants.revoke(self.token)
            return packet
        with patch.object(discovery_adapter,"snapshot",withdraw),self.assertRaises(Denied):
            self.call(prior)

    def test_changed_profile(self):
        prior=self.call()["snapshot"]
        self.policy[0]["id"]="new"
        with self.assertRaises(Conflict):
            self.call(prior)

    def test_outgoing_to_custom_kind(self):
        note=self.confirm("items",title="Review",type="guidance",values={"rule":"Review dependencies"})
        edge=self.confirm("links",type="requires",origin=self.root,target=note)
        self.token=self.grants.issue(self.subject,self.root,links=[edge],neighbors=[note])
        self.policy[0]["reads"]=[dict(need="constraint",root="operation",via="requires",
                                      direction="out",type="guidance",field="rule")]
        item,=self.read()["evidence"]
        self.assertEqual(item["body"],"Review dependencies")
        self.assertEqual(item["trace"]["field"],"rule")
        self.store.write("review",dict(edge,version=2,request_id=str(uuid4()),state="withdrawn"),True)
        self.assertEqual(self.read(),{"status":"abstain"})

    def test_inactive_and_conflicting_practices(self):
        extra=practice("explains","operations")
        self.policy.append(extra)
        self.assertEqual(self.read(),{"status":"abstain"})
        extra["requirements"][0][1]=["other"]
        self.assertEqual(self.read()["status"],"verified")
