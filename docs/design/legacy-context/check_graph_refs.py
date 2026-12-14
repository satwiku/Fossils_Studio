"""Prototype of the proposed graph-reference gate (design only, not wired into the pipeline).

Checks a system graph and a Rule Card against the rules in README.md:
every node a card cites exists, every edge end exists, unresolved edges give a reason,
no orphan nodes, every source keeps path/lines/commit/span_hash, and the fixed vocabularies hold.

Usage: python docs/design/legacy-context/check_graph_refs.py GRAPH.json CARD.json
"""

import json
import sys
from pathlib import Path

EVIDENCE_LEVELS = {"executed", "harnessed", "cited"}
ASSERTED_BY = {"parser", "llm", "sme", "policy_doc", "tests"}
SOURCE_KEYS = ("path", "lines", "commit", "span_hash")


def check(graph: dict, card: dict) -> tuple[list[str], list[str], int]:
    ids = {n["id"] for n in graph["nodes"]}
    errors: list[str] = []

    for edge in graph["edges"]:
        for end in ("from", "to"):
            node = edge[end]
            if node is None and end == "to" and not edge["resolved"]:
                continue
            if node not in ids:
                errors.append(f"edge {edge['type']} at {edge.get('at')}: {end} {node} is not a node")
        if "via" in edge and edge["via"] not in ids:
            errors.append(f"edge {edge['type']} at {edge.get('at')}: via {edge['via']} is not a node")
        if not edge["resolved"] and "reason" not in edge:
            errors.append(f"unresolved edge at {edge.get('at')} has no reason")

    touched = {e["from"] for e in graph["edges"]} | {e["to"] for e in graph["edges"] if e["to"]}
    orphans = sorted(ids - touched)

    cited = [s["node"] for s in card["sources"]]
    cited += [i["field"] for i in card.get("inputs", []) + card.get("outputs", []) if "field" in i]
    errors += [f"card cites {node}, which is not in the graph" for node in cited if node not in ids]

    for source in card["sources"]:
        errors += [f"source {source['node']} has no {key}" for key in SOURCE_KEYS if key not in source]
    if card.get("graph_commit") != graph.get("commit"):
        errors.append("card.graph_commit differs from graph.commit")
    if card.get("evidence", {}).get("level") not in EVIDENCE_LEVELS:
        errors.append(f"evidence.level must be one of {sorted(EVIDENCE_LEVELS)}")
    for assertion in card.get("assertions", []):
        who = assertion["asserted_by"]
        if who not in ASSERTED_BY:
            errors.append(f"assertion {assertion['about']}: asserted_by {who} not allowed")

    unresolved = sum(1 for e in graph["edges"] if not e["resolved"])
    return errors, orphans, unresolved


def main(graph_path: str, card_path: str) -> int:
    graph = json.loads(Path(graph_path).read_text())
    card = json.loads(Path(card_path).read_text())
    errors, orphans, unresolved = check(graph, card)
    print("errors:", errors or "none")
    print("orphan nodes:", orphans or "none")
    print(f"edges: {len(graph['edges'])}, unresolved: {unresolved}")
    return 1 if errors or orphans else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
