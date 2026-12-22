"""Produce a task view only inside the caller's authorized snapshot boundary."""
from task_plan import CoverageGap


def deliver(reads, evidence, excerpt):
    """evidence is an iterable of pre-verified (kind, title, source, body) tuples."""
    approved = {}
    for kind, title, source, body in evidence:
        if (kind, title) in approved or not source or not body:
            raise CoverageGap()
        approved[kind, title] = source, body
    if not reads:
        raise CoverageGap()
    result = []
    for read in reads:
        offer = read.offer
        key = offer.kind, offer.title
        if key not in approved:
            raise CoverageGap()
        source, body = approved[key]
        text = excerpt(body, offer.section) if offer.section else body
        if not text or not text.strip() or text not in body:
            raise CoverageGap()
        result.append(dict(need=offer.need, reasons=list(read.reasons), source=source,
                           section=offer.section, body=text))
    return result
