#!/usr/bin/env python3
"""
graph_query.py — Read-only deterministic queries over a graphify graph.json.

The FAD plugin must stay self-contained: this helper has ZERO third-party
dependencies (stdlib only) and it does NOT import or require the `graphify`
package. It only reads the static artifact that graphify produces at
``<repo>/graphify-out/graph.json`` (NetworkX node-link JSON). When that file is
absent or stale, FAD callers fall back to their existing grep/diff method — the
graph optimizes, it is never required for correctness.

graph.json shape (confirmed against real graphify output):
  top-level keys: directed, multigraph, graph, nodes, links, hyperedges, built_at_commit
  node keys:      id, label, file_type, source_file, source_location, community, norm_label
  link keys:      source, target, relation, confidence, confidence_score, weight, source_file
  relations seen: contains, method (structural AST) · imports, calls, references,
                  implements, extends (dependency) · conceptually_related_to (semantic)

Sub-commands (every one prints a single JSON object to stdout):
  status        <repo> [--head SHA]        -> {exists, built_at_commit, fresh?, nodes, edges}
  exports       <repo> <file>              -> {file, symbols:[{id,label,file_type}]}
  resolve       <repo> <symbol>            -> {symbol, found, definitions:[{id,label,file}]}
  reverse-deps  <repo> <file> [--transitive] -> {file, dependents:[path,...]}
  affected-tests<repo> <file> [<file>...]  -> {changed:[...], tests:[path,...]}
  path          <repo> <a> <b>             -> {a, b, path:[label,...]|null}
  god-nodes     <repo> [--limit N] [--code-only] -> {god_nodes:[{id,label,file,dependents}]}

Exit codes: 0 = ok (a missing graph is reported as {"exists": false}, still 0);
            2 = usage error. Any internal error is caught and emitted as
            {"error": "..."} with exit 0 so callers degrade instead of crashing.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict, deque
from pathlib import Path

# Relations where `source` depends on `target` (caller->callee, importer->imported).
# Structural relations (contains, method) describe file->member ownership, not a
# dependency between files, so they are excluded from impact traversal.
DEP_RELATIONS = {"calls", "imports", "references", "implements", "extends"}


# --------------------------------------------------------------------------- #
# Loading / normalization
# --------------------------------------------------------------------------- #
def graph_path(repo: str) -> Path:
    return Path(repo) / "graphify-out" / "graph.json"


def load_graph(repo: str):
    p = graph_path(repo)
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def edges_of(data) -> list:
    # NetworkX node-link uses "links"; tolerate "edges" just in case.
    return data.get("links") or data.get("edges") or []


def norm(p: str) -> str:
    if not p:
        return ""
    return p.replace("\\", "/").lstrip("./")


def file_matches(node_source_file: str, query: str) -> bool:
    """Match a graph node's source_file against a (possibly repo-prefixed or
    bare-basename) query path. Graph paths are relative to the repo root."""
    a = norm(node_source_file)
    b = norm(query)
    if not a or not b:
        return False
    if a == b:
        return True
    if a.endswith("/" + b) or b.endswith("/" + a):
        return True
    if "/" not in b and a.split("/")[-1] == b:  # bare basename query
        return True
    return False


def is_test_file(p: str) -> bool:
    p = norm(p).lower()
    base = p.split("/")[-1]
    if "/test/" in p or "/tests/" in p or "/__tests__/" in p:
        return True
    if base.endswith(("test.java", "it.java", "tests.java")):
        return True
    if base.endswith((".test.ts", ".test.tsx", ".test.js", ".test.jsx",
                       ".spec.ts", ".spec.tsx", ".spec.js", ".spec.jsx")):
        return True
    if base.startswith("test_") and base.endswith(".py"):
        return True
    if base.endswith(("_test.py", "_test.dart", "_test.go", "_test.kt")):
        return True
    if base.endswith(("test.dart", "test.kt", "test.cs")):
        return True
    if base.endswith(("_spec.rb", "spec.rb")):
        return True
    return False


# --------------------------------------------------------------------------- #
# Indices
# --------------------------------------------------------------------------- #
def node_index(data) -> dict:
    return {n["id"]: n for n in data.get("nodes", []) if "id" in n}


def reverse_dep_index(data) -> dict:
    """target_id -> set(source_id) restricted to dependency relations."""
    idx = defaultdict(set)
    for e in edges_of(data):
        if e.get("relation") in DEP_RELATIONS:
            src, tgt = e.get("source"), e.get("target")
            if src is not None and tgt is not None:
                idx[tgt].add(src)
    return idx


def undirected_adj(data) -> dict:
    adj = defaultdict(set)
    for e in edges_of(data):
        s, t = e.get("source"), e.get("target")
        if s is not None and t is not None:
            adj[s].add(t)
            adj[t].add(s)
    return adj


def ids_for_file(data, file: str) -> set:
    return {n["id"] for n in data.get("nodes", [])
            if "id" in n and file_matches(n.get("source_file", ""), file)}


# --------------------------------------------------------------------------- #
# Query implementations
# --------------------------------------------------------------------------- #
def q_status(data, repo, head=None) -> dict:
    if data is None:
        return {"exists": False, "path": str(graph_path(repo))}
    built = data.get("built_at_commit")
    out = {
        "exists": True,
        "path": str(graph_path(repo)),
        "built_at_commit": built,
        "nodes": len(data.get("nodes", [])),
        "edges": len(edges_of(data)),
    }
    if head is not None:
        head = head.strip()
        # Fresh only when the graph was built at exactly HEAD. A short SHA on
        # either side is accepted via prefix match.
        fresh = bool(built) and (built == head
                                 or built.startswith(head)
                                 or head.startswith(built))
        out["head"] = head
        out["fresh"] = fresh
        out["stale"] = not fresh
    return out


def q_exports(data, file: str) -> dict:
    syms = [
        {"id": n["id"], "label": n.get("label"), "file_type": n.get("file_type")}
        for n in data.get("nodes", [])
        if "id" in n and file_matches(n.get("source_file", ""), file)
    ]
    return {"file": file, "symbols": syms}


def q_resolve(data, symbol: str) -> dict:
    s = symbol.strip().lower()
    defs = []
    for n in data.get("nodes", []):
        label = (n.get("label") or "")
        nl = (n.get("norm_label") or "").lower()
        nid = (n.get("id") or "").lower()
        label_l = label.lower()
        label_base = label_l.rsplit(".", 1)[0]  # strip file extension
        if s and (s == nl or s == label_l or s == label_base
                  or s == nid or nid.endswith("_" + s)):
            defs.append({"id": n.get("id"), "label": label,
                         "file": norm(n.get("source_file", ""))})
    return {"symbol": symbol, "found": bool(defs), "definitions": defs}


def _dependents(data, seed_ids: set, transitive: bool) -> set:
    rev = reverse_dep_index(data)
    result, visited, frontier = set(), set(seed_ids), set(seed_ids)
    while frontier:
        nxt = set()
        for tid in frontier:
            for sid in rev.get(tid, ()):
                if sid not in visited:
                    visited.add(sid)
                    result.add(sid)
                    nxt.add(sid)
        if not transitive:
            break
        frontier = nxt
    return result


def q_reverse_deps(data, file: str, transitive: bool) -> dict:
    idx = node_index(data)
    seed = ids_for_file(data, file)
    dep_ids = _dependents(data, seed, transitive)
    files = sorted({norm(idx[i].get("source_file", "")) for i in dep_ids
                    if idx.get(i, {}).get("source_file")})
    return {"file": file, "transitive": transitive, "dependents": files}


def q_affected_tests(data, changed: list) -> dict:
    idx = node_index(data)
    seed = set()
    for f in changed:
        seed |= ids_for_file(data, f)
    dep_ids = _dependents(data, seed, transitive=True)
    tests = sorted({
        norm(idx[i].get("source_file", "")) for i in dep_ids
        if idx.get(i, {}).get("source_file")
        and is_test_file(idx[i]["source_file"])
    })
    return {"changed": [norm(c) for c in changed], "tests": tests}


def q_god_nodes(data, limit: int = 20, code_only: bool = False) -> dict:
    """Most depended-upon symbols (highest in-degree over dependency relations).
    A proxy for a repo's public surface / important contracts — useful to check a
    CLAUDE.md cross-repo contract against what the code actually exposes."""
    rev = reverse_dep_index(data)  # target_id -> set(source_id)
    idx = node_index(data)
    scored = []
    for tid, srcs in rev.items():
        n = idx.get(tid)
        if not n:
            continue
        if code_only and n.get("file_type") != "code":
            continue
        scored.append((len(srcs), tid))
    # sort by dependents desc, then id asc for stable output
    scored.sort(key=lambda t: (-t[0], t[1]))
    out = [
        {"id": tid, "label": idx[tid].get("label"),
         "file": norm(idx[tid].get("source_file", "")), "dependents": cnt}
        for cnt, tid in scored[:limit]
    ]
    return {"limit": limit, "god_nodes": out}


def _best_node_id(data, term: str):
    r = q_resolve(data, term)
    if r["found"]:
        return r["definitions"][0]["id"]
    # fall back to a file match (first symbol in that file)
    fids = ids_for_file(data, term)
    return next(iter(sorted(fids)), None)


def q_path(data, a: str, b: str) -> dict:
    src = _best_node_id(data, a)
    dst = _best_node_id(data, b)
    if src is None or dst is None or src == dst:
        return {"a": a, "b": b, "path": None,
                "reason": "endpoint not found" if (src is None or dst is None) else "same node"}
    adj = undirected_adj(data)
    idx = node_index(data)
    parent = {src: None}
    dq = deque([src])
    while dq:
        cur = dq.popleft()
        if cur == dst:
            break
        for nb in adj.get(cur, ()):
            if nb not in parent:
                parent[nb] = cur
                dq.append(nb)
    if dst not in parent:
        return {"a": a, "b": b, "path": None, "reason": "no path"}
    chain, cur = [], dst
    while cur is not None:
        chain.append(idx.get(cur, {}).get("label") or cur)
        cur = parent[cur]
    chain.reverse()
    return {"a": a, "b": b, "path": chain}


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Read-only queries over a graphify graph.json")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("status"); s.add_argument("repo"); s.add_argument("--head", default=None)
    e = sub.add_parser("exports"); e.add_argument("repo"); e.add_argument("file")
    r = sub.add_parser("resolve"); r.add_argument("repo"); r.add_argument("symbol")
    rd = sub.add_parser("reverse-deps"); rd.add_argument("repo"); rd.add_argument("file")
    rd.add_argument("--transitive", action="store_true")
    at = sub.add_parser("affected-tests"); at.add_argument("repo"); at.add_argument("files", nargs="+")
    pa = sub.add_parser("path"); pa.add_argument("repo"); pa.add_argument("a"); pa.add_argument("b")
    gn = sub.add_parser("god-nodes"); gn.add_argument("repo")
    gn.add_argument("--limit", type=int, default=20); gn.add_argument("--code-only", action="store_true")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        # status must answer even when the graph is absent.
        if args.cmd == "status":
            data = load_graph(args.repo)
            print(json.dumps(q_status(data, args.repo, args.head)))
            return 0

        data = load_graph(args.repo)
        if data is None:
            print(json.dumps({"exists": False, "path": str(graph_path(args.repo))}))
            return 0

        if args.cmd == "exports":
            out = q_exports(data, args.file)
        elif args.cmd == "resolve":
            out = q_resolve(data, args.symbol)
        elif args.cmd == "reverse-deps":
            out = q_reverse_deps(data, args.file, args.transitive)
        elif args.cmd == "affected-tests":
            out = q_affected_tests(data, args.files)
        elif args.cmd == "path":
            out = q_path(data, args.a, args.b)
        elif args.cmd == "god-nodes":
            out = q_god_nodes(data, args.limit, args.code_only)
        else:  # unreachable (argparse required=True)
            return 2
        print(json.dumps(out))
        return 0
    except Exception as exc:  # degrade, never crash the caller
        print(json.dumps({"error": str(exc)}))
        return 0


if __name__ == "__main__":
    sys.exit(main())
