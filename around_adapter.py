"""One project and one SQLite snapshot for the whole traversal, including reverse lookups."""
from uuid import UUID

from around_domain import Edge, Query, TooBroad, Work
from key_adapter import declaration
import reference_application
from reference_adapter import SQLiteReferences


def parse(params):
    if (params.keys() - {"id", "depth", "direction", "fields"}
            or not all(isinstance(v, str) for v in params.values())
            or str(UUID(params["id"])) != params["id"]
            or params.get("depth", "1") not in ("1", "2", "3")):
        raise ValueError("invalid impact query")
    return Query(params["id"], int(params.get("depth", "1")), params.get("direction", "both"),
                 tuple(params["fields"].split(",")) if "fields" in params else ())


class SQLiteImpact:
    def __init__(self, db, catalog, links):
        self.db = db
        self.links = links
        self.types = {entry["id"]: entry for entry in catalog["concepts"]}
        self.labels = {entry["id"]: entry["label"] for entry in catalog["relations"]}
        self.reader = SQLiteReferences(db)
        self.items = {}
        self.outgoing = {}
        self.incoming = None

    def item(self, subject):
        if subject not in self.items:
            row = self.reader.keys.visible(subject)
            if row is None:
                return None
            result = {k: row[k] for k in ("id", "revision", "title", "source", "type", "version")}
            identity = declaration(self.types[row["type"]])
            if identity:
                key = identity.identify(row["values"])
                result.update(repository=key.repository, key=dict(key.parts))
            if "reading" in row:
                origin = self.reader.source(subject)
                result.update({k: origin[k] for k in ("reading", "producer", "source_revision", "received_at")})
            self.items[subject] = result
        return self.items[subject]

    def references(self, subject):
        if subject not in self.outgoing:
            data = reference_application.read(subject, self.reader)
            self.outgoing[subject] = [Edge.reference(subject, row) for row in data["references"]] if data else []
        return self.outgoing[subject]

    def reverse(self):
        # Resolve against the very same catalog revisions and visible targets as the outbound read.
        # Neither stale revisions nor unconfirmed references participate in this index.
        rows = self.db.execute("""SELECT v.id FROM visible_item v
            JOIN reading_references p ON p.subject=v.id AND p.revision=v.revision ORDER BY v.id LIMIT 513""")
        index = {}
        count = 0
        for n, row in enumerate(rows, 1):
            if n > 512:
                raise TooBroad()
            edges = self.references(row["id"])
            count += len(edges)
            if count > 4096:
                raise TooBroad()
            for edge in edges:
                if edge.target is not None:
                    index.setdefault(edge.target, []).append(edge)
        return index

    def adjacent(self, node, direction):
        if not isinstance(node, Work):
            for row in sorted(self.links(self.db, node), key=lambda r: r["id"]):
                link = {k: row[k] for k in ("id", "revision", "version", "source")}
                link["label"] = self.labels[row["type"]]
                yield Edge((row["id"],), row["src"], row["dst"], row["type"], dict(link=link))
            if direction != "in":
                yield from self.references(node)
        if direction != "out":
            if self.incoming is None:
                self.incoming = self.reverse()
            yield from self.incoming.get(node, ())
