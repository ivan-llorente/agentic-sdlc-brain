"""Local pilot only. Never expose this HTTP server to the network."""
import argparse
import json
import os
import secrets
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from context_adapter import ContextGrants, PREFIX as CONTEXT_PREFIX, restricted_context
from context_domain import Denied
from task_context import context
from memory import Memory, Conflict
from knowledge import Knowledge, Missing
from batch_domain import Rejection
from around_domain import TooBroad


def unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


ASSETS = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/knowledge.js": ("knowledge.js", "text/javascript"),
          "/app.css": ("app.css", "text/css")}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Keep queries out of access logs.

    def reply(self, status, data, mime="application/json"):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def serve(self):
        host = f"127.0.0.1:{self.server.server_port}"
        if self.headers.get("Host") != host or self.headers.get("Origin", "http://" + host) != "http://" + host:
            return self.reply(403, {"error": "origin"})
        path = urlsplit(self.path)
        get = self.command == "GET"
        if len(self.headers.get_all("Authorization", ())) > 1:
            raise Denied()
        auth = self.headers.get("Authorization", "").encode("latin1")
        grant = None
        if auth.startswith(b"Bearer " + CONTEXT_PREFIX.encode()):
            grants = getattr(self.server, "context_grants", None)
            if (grants is None or self.command != "POST" or self.path != "/v2/context"
                    or len(self.headers.get_all("X-Context-Snapshot", ())) > 1):
                raise Denied()
            token = auth[7:].decode("ascii")
            grant = grants.lookup(self.server.memory, token)
        if get and path.path in ASSETS:
            filename, mime = ASSETS[path.path]
            return self.reply(200, (self.server.ui / filename).read_bytes(), mime)
        reviewer = secrets.compare_digest(auth, b"Bearer " + self.server.reviewer.encode())
        producer_token = None
        if grant is None and not reviewer and not secrets.compare_digest(auth, b"Bearer " + self.server.client.encode()):
            if path.path != "/v2/batches" or get or not auth.startswith(b"Bearer "):
                return self.reply(401, {"error": "authorization"})
            producer_token = auth[7:].decode("ascii")
        memory = self.server.memory
        if not get:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 65536 or self.headers.get_content_type() != "application/json":
                return self.reply(400, {"error": "body"})
            payload = json.loads(self.rfile.read(length).decode(), object_pairs_hook=unique_fields)
            if not isinstance(payload, dict):
                raise ValueError()
        if grant is not None:
            result = restricted_context(memory, grant, payload, self.headers.get("X-Context-Snapshot"))
            if (getattr(self.server, "context_grants", None) is not grants
                    or grants.lookup(self.server.memory, token) is not grant):
                raise Denied()
            return self.reply(200, {"schema": 2, "project": memory.project, **result})
        if path.path.startswith("/v2/"):
            operation = path.path[4:]
            store = self.server.knowledge
            if get:
                params = parse_qs(path.query, strict_parsing=True, keep_blank_values=True)
                if any(len(values) != 1 for values in params.values()):
                    raise ValueError("duplicate parameter")
                result = store.read(operation, {k: v[0] for k, v in params.items()}, reviewer)
            elif operation in ("drafts", "drafts/get", "drafts/list", "drafts/review") and not path.query:
                # Inspect the decoded documents too, including JSON-escaped token characters.
                if operation in ("drafts", "drafts/review"):
                    material = [payload]
                    if operation == "drafts":
                        material.extend(json.loads(payload[name]) for name in ("document", "profile"))
                    decoded = json.dumps(material)
                    if any(token in decoded for token in (self.server.client, self.server.reviewer)):
                        raise ValueError("private credential")
                result = store.drafts(operation, payload, reviewer)
            elif operation == "find" and not path.query:
                result = store.find(payload)
            elif operation == "get" and not path.query:
                result = store.get(payload)
            elif operation == "context" and not path.query:
                result = context(memory, payload, self.headers.get("X-Context-Snapshot"))
            elif not path.query:
                result = store.write(operation, payload, reviewer, producer_token=producer_token)
            else:
                raise ValueError("query")
            return self.reply(200, {"schema": 2, "project": memory.project, **result})
        if path.path == "/v1/decisions":
            if get:
                query = parse_qs(path.query)
                pending = query.get("state", ["confirmed"])[0] == "pending"
                if pending and not reviewer:
                    return self.reply(403, {"error": "reviewer"})
                items = list(memory.find(query.get("q", [""])[0], pending))
                result = {"items": items}
            else:
                result = memory.propose(payload, "web" if reviewer else "cli")
        elif path.path == "/v1/review" and not get and reviewer:
            result = memory.review(payload)
        else:
            return self.reply(403, {"error": "route or privilege"})
        self.reply(200, {"schema": 1, "project": memory.project, **result})

    def handle_api(self):
        try:
            self.serve()
        except Denied:
            self.reply(401, {"error": "authorization"})
        except TooBroad:
            self.reply(422, {"error": "around_limit"})
        except Rejection as error:
            self.reply(400, dict(error="batch_rejected", reason=error.reason, position=error.position))
        except PermissionError:
            self.reply(403, {"error": "reviewer"})
        except Missing:
            self.reply(404, {"error": "not found"})
        except Conflict:
            self.reply(409, {"error": "stale or invalid transition"})
        except (ValueError, KeyError, TypeError, RecursionError):
            self.reply(400, {"error": "invalid fields"})
        except (OSError, sqlite3.Error):
            self.reply(503, {"error": "unavailable"})

    do_GET = do_POST = handle_api


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--ui", type=Path, default=Path(__file__).resolve().parents[1] / "agentic-sdlc-ui")
    args = parser.parse_args()
    serve_local(args.project, args.data, args.port, args.ui)


def serve_local(project, data, port, ui, *, configure_context=None):
    os.umask(0o077)
    data.mkdir(parents=True, exist_ok=True, mode=0o700)
    if data.stat().st_mode & 0o077:
        raise SystemExit("Use a private directory with mode 0700")
    for filename, _ in ASSETS.values():
        if filename != "knowledge.js" and not (ui / filename).is_file():
            raise SystemExit("Missing UI files, check --ui")
    memory = Memory(data / "memory.sqlite3", project)
    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as http:
        http.memory, http.ui = memory, ui
        http.knowledge = Knowledge(memory)
        http.client, http.reviewer = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        if configure_context is not None:
            http.context_grants = ContextGrants(memory)
            configure_context(http.context_grants)
        config = {"project": project, "token": http.client, "port": http.server_port}
        temp = data / (secrets.token_hex(8) + ".tmp")
        temp.write_text(json.dumps(config), encoding="utf-8")
        temp.replace(data / "client.json")
        print(f"http://127.0.0.1:{http.server_port}/#{http.reviewer}", flush=True)
        try:
            http.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
