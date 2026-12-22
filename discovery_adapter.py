"""In-process practice reads. The host chooses the practices and task grant."""
import context_application
from context_adapter import SQLiteView, _selector
from discovery_domain import discover
from task_context import snapshot
from task_plan import CoverageGap


def restricted_discovery(memory, grants, token, subject, signals, practices, expected=None):
    grant = grants.lookup(memory, token)
    selector = _selector(subject)
    grant.authorize(memory.project, selector)
    facts = sorted(set(signals))

    def resolve(db, catalog):
        row = context_application.read(grant, memory.project, selector, SQLiteView(db))
        try:
            return discover(facts, practices, catalog, [row], no_sections)
        except CoverageGap:
            return []

    packet = snapshot(memory, [subject, facts, practices], expected, resolve)
    grants.lookup(memory, token)
    if expected is not None:
        return {"status":"verified", "evidence":packet["results"],
                "snapshot":packet["snapshot"]} if packet["results"] else {"status":"abstain"}
    return packet


def no_sections(body, section):
    raise CoverageGap()
