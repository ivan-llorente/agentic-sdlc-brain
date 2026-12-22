"""One declared route per need. Inputs are already scoped by the caller's authority."""
from task_plan import CoverageGap, Requirement, needs


def require(condition):
    if not condition:
        raise CoverageGap()


def routes(signals, practices):
    chosen = {}
    for practice in practices:
        rules = []
        for key, when, reason in practice["requirements"]:
            require(isinstance(when, list) and all(isinstance(s, str) and s for s in when))
            rules.append(Requirement(key, frozenset(when), reason))
        active = [rule for rule in rules if rule.when <= signals]
        if not active:
            continue
        for need, reasons in needs(signals, active).items():
            matches = [r for r in practice["reads"] if r["need"] == need]
            require(len(matches) == 1)
            route = matches[0]
            require(not route.keys() - {"need","root","via","direction","type","format",
                                        "field","section"})
            require(all(isinstance(v,str) and v for v in route.values()))
            require(("via" in route) == ("direction" in route))
            require("root" in route and "type" in route)
            previous, owners, why = chosen.setdefault(need, (route, set(), set()))
            require(previous == route)
            owners.add(practice["id"])
            why.update(reasons)
    require(0 < len(chosen) <= 32)
    return chosen


def candidates(route, catalog, roots):
    types = {c["id"]: c for c in catalog["concepts"]}
    start, end = route["root"], route["type"]
    require(start in types and end in types)
    if "field" in route:
        require(any(p["id"] == route["field"] and p["primitive"] == "string"
                    for p in types[end]["properties"]))
    else:
        require(end == "decision")
    if "via" in route:
        direction = route["direction"]
        require(direction in ("in","out"))
        pair = (start,end) if direction == "out" else (end,start)
        require(any(r["id"] == route["via"] and (r["origin"],r["target"]) == pair
                    for r in catalog["relations"]))
    else:
        require(start == end)
    for row in roots:
        root = row.get("item")
        if not root or root["type"] != start or root["state"] != "confirmed":
            continue
        if "via" not in route:
            yield root, None, root
            continue
        for edge in row["links"]:
            if (edge["state"] != "confirmed" or edge["type"] != route["via"]
                    or edge["direction"] != direction):
                continue
            other = edge["other"]
            left, right = (root,other) if direction == "out" else (other,root)
            require((edge["src"],edge["src_rev"],edge["dst"],edge["dst_rev"]) ==
                    (left["id"],left["revision"],right["id"],right["revision"]))
            require(other["type"] == end and other["state"] == "confirmed")
            yield root, edge, other


def discover(signals, practices, catalog, roots, excerpt):
    """No ranking by text, title or insertion order. Fail the whole packet on a gap."""
    selected = routes(frozenset(signals), practices)
    results = []
    for need, (route, owners, why) in sorted(selected.items()):
        matches = [path for path in candidates(route,catalog,roots)
                   if "format" not in route or path[2].get("kind") == route["format"]]
        require(len(matches) == 1)
        root, edge, item = matches[0]
        body = item["values"].get(route["field"]) if "field" in route else item["body"]
        require(isinstance(body,str) and item["source"])
        section = route.get("section","")
        text = excerpt(body,section) if section else body
        require(text and text.strip() and text in body)
        trace = dict(catalog=catalog["version"], root=root["type"], target=item["type"],
                     version=item["revision"], practices=sorted(owners))
        if edge:
            trace.update(relation=edge["type"], direction=edge["direction"],
                         relation_source=edge["source"], relation_revision=edge["revision"],
                         root_source=root["source"], root_revision=root["revision"])
        if "field" in route:
            trace["field"] = route["field"]
        results.append(dict(need=need, reasons=sorted(why), source=item["source"],
                            section=section, body=text, trace=trace))
    return results
