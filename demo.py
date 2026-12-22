"""Disposable local example. Only synthetic history is seeded. The move awaits review."""
import tempfile
from pathlib import Path
from uuid import uuid4

from knowledge import Knowledge
from memory import Memory
from server import serve_local


def seed(folder):
    project = "Laboratorio"
    memory = Memory(folder / "memory.sqlite3", project)
    store = Knowledge(memory)

    def send(path, version=2, **fields):
        return store.write(path, dict(version=version, request_id=uuid4().hex, **fields),
                           path in {"catalog", "review"})

    def fixture(path, **fields):
        record = send(path, **fields)
        signed = send("review", id=record["id"], revision=1, state="confirmed")
        return dict(id=signed["id"], revision=signed["revision"])

    props = [dict(id="repo", label="Repositorio", primitive="string", required=True),
             dict(id="path", label="Ruta", primitive="string", required=True)]
    send("catalog", version=1, source="Ejemplo local",
         concepts=[dict(id="file", label="Archivo", description="Archivo de prueba", properties=props)],
         relations=[dict(id="affects", label="afecta a", inverse="recibe", description="Ámbito del acuerdo",
                         origin="decision", target="file")])
    decision = memory.propose(dict(kind="ADR", title="Conservar referencia",
                                    body="El importador todavía consume la columna.", source="Contrato v1"), "web")
    memory.review(dict(id=decision["id"], revision=1, state="confirmed"))
    selector = dict(type="file", values=dict(repo="demo/exportador", path="a.txt"))
    item = fixture("items", **selector, source="demo/exportador@feb0123", title="Exportador",
                   location=dict(field="path", valid_from="2025-03-01T00:00:00Z"))
    fixture("links", type="affects", origin=dict(id=decision["id"], revision=2), target=item,
            source="Contrato v1")
    send("moves", subject=selector, field="path", destination="b.txt",
         valid_from="2025-03-08T00:00:00Z", source="demo/exportador@a6f2891")
    return project


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        data = Path(temp)
        serve_local(seed(data), data, 0, Path(__file__).resolve().parents[1] / "agentic-sdlc-ui")
