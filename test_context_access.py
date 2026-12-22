"""One task reader. The control client can see the withheld material."""
import json
import secrets
import tempfile
import unittest
from contextlib import closing
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from uuid import uuid4

import context_application
import server
from batch_domain import Base
from context_adapter import ContextGrants
from context_domain import Denied, Grant, Selector
from knowledge import Knowledge
from memory import Memory


class Policy(unittest.TestCase):
    def setUp(self):
        self.selector = Selector.create("sample", {"size": 1})
        self.grant = Grant("project", self.selector, Base("root", 2),
                           frozenset([Base("edge", 2)]), frozenset([Base("neighbor", 2)]))
        self.link = dict(id="edge", revision=2, state="confirmed", src="root", src_rev=2,
                         dst="neighbor", dst_rev=2)

    def test_project_and_typed_conditions_checked_before_lookup(self):
        for project, value in (("elsewhere", 1), ("project", True), ("project", "1")):
            with self.assertRaises(Denied):
                context_application.read(self.grant, project, Selector.create("sample", {"size": value}), None)

    def test_orientation_state_and_both_signed_revisions(self):
        pin = Base("edge", 2)
        self.assertEqual(self.grant.connection(pin, self.link), ("out", Base("neighbor", 2)))
        for change in (dict(src_rev=3), dict(dst_rev=3), dict(src="other"), dict(dst="other"),
                       dict(state="withdrawn"), dict(id="unknown"), dict(revision=3)):
            self.assertIsNone(self.grant.connection(pin, dict(self.link, **change)))

    def test_inconsistent_port_cannot_substitute_neighbor(self):
        class View:
            def item(self, identifier):
                return dict(id=identifier, revision=2 if identifier == "root" else 3,
                            state="confirmed", type="sample", values={"size": 1})

            def link(view, identifier):
                return self.link

        result = context_application.read(self.grant, "project", self.selector, View())
        self.assertEqual(result["status"], "no_visible_links")
        self.assertEqual(result["links"], [])


class TaskReader(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.memory = Memory(Path(tmp.name) / "db", "example")
        self.store = Knowledge(self.memory)
        properties = [dict(id=name, label=name, required=True, primitive="string")
                      for name in ("repo", "method", "path")]
        operation = dict(id="operation", label="Operation", description="HTTP", properties=properties)
        relationship = dict(origin="decision", target="operation", label="covers",
                            inverse="covered by", description="Example")
        self.store.write("catalog", dict(request_id="catalog", version=1, source="example",
                         concepts=[operation], relations=[dict(relationship, id=k)
                                                         for k in ("covers", "comment")]), True)
        self.selector = dict(type="operation", values=dict(repo="org/shop", method="GET", path="/basket"))
        self.query = dict(subjects=[self.selector])
        self.root = self.confirm("items", "public", title="Basket", **self.selector)
        self.common = self.decision("PDR", "List units separately")
        self.link = self.confirm("links", "contract", type="covers", origin=self.common, target=self.root)
        self.grants = ContextGrants(self.memory)
        self.token = self.issue()
        http = self.http = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        http.memory, http.knowledge, http.context_grants = self.memory, self.store, self.grants
        http.client, http.reviewer = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        thread = Thread(target=http.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(http.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(http.shutdown)

    def issue(self, **changes):
        args = dict(selector=self.selector, root=self.root, links=[self.link], neighbors=[self.common])
        return self.grants.issue(**dict(args, **changes))

    def confirm(self, path, source, **data):
        pending = self.store.write(path, dict(version=2, request_id=str(uuid4()), source=source, **data), False)
        result = self.store.write("review", dict(pending, version=2, request_id=str(uuid4()), state="confirmed"), True)
        return dict(id=result["id"], revision=result["revision"])

    def decision(self, kind, body):
        pending = self.memory.propose(dict(kind=kind, title="Units", body=body, source=body), "cli")
        self.memory.review(dict(pending, state="confirmed"))
        return dict(id=pending["id"], revision=2)

    def call(self, token, snapshot=None, data=None, method="POST", path="/v2/context", status=200):
        headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
        if snapshot is not None:
            headers["X-Context-Snapshot"] = snapshot
        with closing(HTTPConnection("127.0.0.1", self.http.server_port, timeout=5)) as client:
            client.request(method, path, json.dumps(self.query if data is None else data), headers)
            response = client.getresponse()
            raw = response.read()
            self.assertEqual(response.status, status)
            if status == 401:
                self.assertEqual(json.loads(raw), {"error": "authorization"})
            if status == 409:
                self.assertEqual(json.loads(raw), {"error": "stale or invalid transition"})
            return raw

    def packet(self, token):
        first = self.call(token)
        return first, self.call(token, json.loads(first)["snapshot"])

    def test_hidden_link_and_hidden_match_leave_both_bodies_byte_identical(self):
        before = self.packet(self.token)
        self.assertEqual(before, self.packet(self.http.client))
        result = json.loads(before[1])["results"][0]
        self.assertEqual(result["links"][0]["other"]["body"], "List units separately")
        note = self.decision("MD", "WITHHELD NOTE")
        edge = self.confirm("links", "WITHHELD LINK", type="comment", origin=note, target=self.root)
        full = self.packet(self.http.client)
        for marker in ("WITHHELD NOTE", "WITHHELD LINK", note["id"], edge["id"]):
            self.assertIn(marker.encode(), full[1])
            self.assertNotIn(marker.encode(), before[1])
        self.assertEqual(before, self.packet(self.token))
        self.call(self.token, json.loads(full[0])["snapshot"], status=409)
        self.confirm("items", "other", title="WITHHELD MATCH", **self.selector)
        self.assertIn(b"ambiguous", self.packet(self.http.client)[1])
        self.assertEqual(before, self.packet(self.token))
        self.assertEqual(self.call(self.token, json.loads(before[0])["snapshot"]), before[1])

    def test_missing_or_stale_permission_hides_entire_link(self):
        expected = self.packet(self.issue(links=[], neighbors=[]))
        self.assertEqual(json.loads(expected[1])["results"][0]["status"], "no_visible_links")
        for change in (dict(neighbors=[]), dict(links=[]), dict(links=[dict(self.link, revision=3)]),
                       dict(neighbors=[dict(self.common, revision=3)])):
            self.assertEqual(self.packet(self.issue(**change)), expected)
        stale = self.issue(root=dict(self.root, revision=3))
        self.assertEqual(json.loads(self.packet(stale)[1])["results"], [{"status": "unresolved"}])

    def test_no_other_selector_time_cut_permission_or_route(self):
        for data in (dict(subjects=[self.selector] * 2), dict(subjects=[dict(id=self.root["id"])]),
                     dict(subjects=[dict(self.selector, values={"path": "/basket"})]),
                     dict(self.query, known_at="2025-01-01T00:00:00Z"),
                     dict(self.query, grant={"links": [self.link]})):
            self.call(self.token, data=data, status=401)
        for method, path in (("GET", "/v1/decisions"), ("POST", "/v1/decisions"), ("POST", "/v1/review"),
                             ("POST", "/v2/find"), ("POST", "/v2/get"), ("GET", "/v2/items"),
                             ("GET", "/v2/catalog"), ("GET", "/v2/context"), ("POST", "/v2/context?scope=all"),
                             ("POST", "/v2/batches"), ("POST", "/v2/drafts"), ("POST", "/v2/integrations")):
            self.call(self.token, method=method, path=path, status=401)

    def test_disabled_by_default_and_bound_to_one_workspace(self):
        del self.http.context_grants
        self.call(self.token, status=401)
        self.http.context_grants = self.grants
        self.http.memory = Memory(self.memory.path, self.memory.project)
        self.call(self.token, status=401)

    def test_startup_hook_keeps_the_task_token_out_of_files_and_output(self):
        data = self.memory.path.parent
        ui = data / "assets"
        ui.mkdir()
        for filename, _ in server.ASSETS.values():
            (ui / filename).touch()
        issued = []

        def configure(grants):
            issued.append(grants.issue(self.selector, self.root))

        with patch.object(server.os, "umask"), patch("server.print") as output, \
                patch.object(ThreadingHTTPServer, "serve_forever", autospec=True) as serve:
            server.serve_local("example", data, 0, ui)
            self.assertFalse(hasattr(serve.call_args.args[0], "context_grants"))
            server.serve_local("example", data, 0, ui, configure_context=configure)
            self.assertIsInstance(serve.call_args.args[0].context_grants, ContextGrants)
        token, = issued
        self.assertNotIn(token, str(output.call_args_list))
        for path in data.iterdir():
            if path.is_file():
                self.assertNotIn(token.encode(), path.read_bytes())

    def test_revoke_between_calls_and_recheck_before_reply(self):
        stamp = json.loads(self.call(self.token))["snapshot"]
        self.grants.revoke(self.token)
        self.call(self.token, stamp, status=401)
        self.call(self.token, status=401)
        replacement = self.issue()
        resolve = server.restricted_context

        def revoke_after_read(*args):
            result = resolve(*args)
            self.grants.revoke(replacement)
            return result

        with patch.object(server, "restricted_context", revoke_after_read):
            self.call(replacement, stamp, status=401)

    def test_withdrawal_invalidates_previous_snapshot(self):
        stamp = json.loads(self.call(self.token))["snapshot"]
        self.memory.review(dict(self.common, state="withdrawn"))
        self.call(self.token, stamp, status=409)
        self.assertEqual(self.packet(self.token), self.packet(self.issue(links=[], neighbors=[])))
