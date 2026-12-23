import json
import subprocess
import sys
from pathlib import Path

import graph_query as gq

SCRIPT = Path(__file__).parent / "graph_query.py"


# --------------------------------------------------------------------------- #
# Fixture — mirrors the real graphify shape: Item (util) <- StockService
# (calls Item) <- StockServiceTest (calls StockService). Other is
# unrelated. Edges store source=caller/importer, target=callee/imported.
# --------------------------------------------------------------------------- #
def write_graph(repo: Path, built_at="abc123"):
    g = {
        "directed": False,
        "multigraph": False,
        "graph": {},
        "built_at_commit": built_at,
        "nodes": [
            {"id": "util_item", "label": "Item.java", "file_type": "code",
             "source_file": "src/main/java/Item.java", "norm_label": "item.java"},
            {"id": "svc_stock", "label": "StockService.java", "file_type": "code",
             "source_file": "src/main/java/StockService.java", "norm_label": "stockservice.java"},
            {"id": "test_stock", "label": "StockServiceTest.java", "file_type": "code",
             "source_file": "src/test/java/StockServiceTest.java", "norm_label": "stockservicetest.java"},
            {"id": "other", "label": "Other.java", "file_type": "code",
             "source_file": "src/main/java/Other.java", "norm_label": "other.java"},
        ],
        "links": [
            {"source": "svc_stock", "target": "util_item", "relation": "calls",
             "confidence": "EXTRACTED", "weight": 1.0},
            {"source": "test_stock", "target": "svc_stock", "relation": "calls",
             "confidence": "EXTRACTED", "weight": 1.0},
            # structural edge must NOT count as a dependency:
            {"source": "svc_stock", "target": "util_item", "relation": "contains",
             "confidence": "EXTRACTED", "weight": 1.0},
        ],
        "hyperedges": [],
    }
    out = repo / "graphify-out"
    out.mkdir(parents=True, exist_ok=True)
    (out / "graph.json").write_text(json.dumps(g), encoding="utf-8")
    return repo


def run_cli(args):
    return subprocess.run([sys.executable, str(SCRIPT), *args],
                          capture_output=True, text=True)


# --------------------------------------------------------------------------- #
# status
# --------------------------------------------------------------------------- #
def test_status_absent_graph(tmp_path):
    out = gq.q_status(gq.load_graph(str(tmp_path)), str(tmp_path))
    assert out["exists"] is False


def test_status_present_counts(tmp_path):
    write_graph(tmp_path)
    out = gq.q_status(gq.load_graph(str(tmp_path)), str(tmp_path))
    assert out["exists"] is True
    assert out["built_at_commit"] == "abc123"
    assert out["nodes"] == 4 and out["edges"] == 3


def test_status_freshness(tmp_path):
    write_graph(tmp_path, built_at="abc123")
    data = gq.load_graph(str(tmp_path))
    assert gq.q_status(data, str(tmp_path), head="abc123")["fresh"] is True
    assert gq.q_status(data, str(tmp_path), head="deadbeef")["fresh"] is False
    # short-SHA prefix match
    assert gq.q_status(data, str(tmp_path), head="abc123def456")["fresh"] is True


# --------------------------------------------------------------------------- #
# exports / resolve
# --------------------------------------------------------------------------- #
def test_exports_lists_file_symbols(tmp_path):
    write_graph(tmp_path)
    data = gq.load_graph(str(tmp_path))
    out = gq.q_exports(data, "src/main/java/Item.java")
    ids = {s["id"] for s in out["symbols"]}
    assert "util_item" in ids and "svc_stock" not in ids


def test_resolve_found_and_missing(tmp_path):
    write_graph(tmp_path)
    data = gq.load_graph(str(tmp_path))
    assert gq.q_resolve(data, "Item")["found"] is True            # by label base
    assert gq.q_resolve(data, "item.java")["found"] is True       # by norm_label
    assert gq.q_resolve(data, "Nonexistent")["found"] is False


def test_resolve_file_field(tmp_path):
    write_graph(tmp_path)
    data = gq.load_graph(str(tmp_path))
    d = gq.q_resolve(data, "StockService")["definitions"][0]
    assert d["file"] == "src/main/java/StockService.java"


# --------------------------------------------------------------------------- #
# reverse-deps
# --------------------------------------------------------------------------- #
def test_reverse_deps_direct(tmp_path):
    write_graph(tmp_path)
    data = gq.load_graph(str(tmp_path))
    out = gq.q_reverse_deps(data, "src/main/java/Item.java", transitive=False)
    assert "src/main/java/StockService.java" in out["dependents"]
    # direct only: the test (2 hops away) is not included
    assert "src/test/java/StockServiceTest.java" not in out["dependents"]


def test_reverse_deps_transitive(tmp_path):
    write_graph(tmp_path)
    data = gq.load_graph(str(tmp_path))
    out = gq.q_reverse_deps(data, "src/main/java/Item.java", transitive=True)
    assert "src/main/java/StockService.java" in out["dependents"]
    assert "src/test/java/StockServiceTest.java" in out["dependents"]


def test_reverse_deps_basename_query(tmp_path):
    write_graph(tmp_path)
    data = gq.load_graph(str(tmp_path))
    out = gq.q_reverse_deps(data, "Item.java", transitive=False)
    assert "src/main/java/StockService.java" in out["dependents"]


# --------------------------------------------------------------------------- #
# affected-tests
# --------------------------------------------------------------------------- #
def test_affected_tests_finds_transitive_test(tmp_path):
    write_graph(tmp_path)
    data = gq.load_graph(str(tmp_path))
    out = gq.q_affected_tests(data, ["src/main/java/Item.java"])
    assert out["tests"] == ["src/test/java/StockServiceTest.java"]


def test_affected_tests_unrelated_is_empty(tmp_path):
    write_graph(tmp_path)
    data = gq.load_graph(str(tmp_path))
    out = gq.q_affected_tests(data, ["src/main/java/Other.java"])
    assert out["tests"] == []


# --------------------------------------------------------------------------- #
# path
# --------------------------------------------------------------------------- #
def test_path_between_nodes(tmp_path):
    write_graph(tmp_path)
    data = gq.load_graph(str(tmp_path))
    out = gq.q_path(data, "Item", "StockServiceTest")
    assert out["path"] is not None
    assert out["path"][0] == "Item.java"
    assert out["path"][-1] == "StockServiceTest.java"


# --------------------------------------------------------------------------- #
# god-nodes
# --------------------------------------------------------------------------- #
def test_god_nodes_ranks_by_dependents(tmp_path):
    write_graph(tmp_path)
    data = gq.load_graph(str(tmp_path))
    out = gq.q_god_nodes(data, limit=10)
    ids = [g["id"] for g in out["god_nodes"]]
    # Item and StockService are each depended on once; Other never is.
    assert "util_item" in ids and "svc_stock" in ids
    assert "other" not in ids
    assert all(g["dependents"] >= 1 for g in out["god_nodes"])


def test_god_nodes_limit(tmp_path):
    write_graph(tmp_path)
    data = gq.load_graph(str(tmp_path))
    assert len(gq.q_god_nodes(data, limit=1)["god_nodes"]) == 1


# --------------------------------------------------------------------------- #
# is_test_file heuristic
# --------------------------------------------------------------------------- #
def test_is_test_file_variants():
    assert gq.is_test_file("src/test/java/FooTest.java")
    assert gq.is_test_file("a/Foo.test.ts")
    assert gq.is_test_file("a/Foo.spec.tsx")
    assert gq.is_test_file("tests/test_foo.py")
    assert gq.is_test_file("a/foo_test.dart")
    assert not gq.is_test_file("src/main/java/Foo.java")
    assert not gq.is_test_file("a/Foo.ts")


# --------------------------------------------------------------------------- #
# CLI smoke (the form the FAD skills actually invoke)
# --------------------------------------------------------------------------- #
def test_cli_status_absent(tmp_path):
    r = run_cli(["status", str(tmp_path)])
    assert r.returncode == 0
    assert json.loads(r.stdout)["exists"] is False


def test_cli_affected_tests(tmp_path):
    write_graph(tmp_path)
    r = run_cli(["affected-tests", str(tmp_path), "src/main/java/Item.java"])
    assert r.returncode == 0
    assert json.loads(r.stdout)["tests"] == ["src/test/java/StockServiceTest.java"]


def test_cli_status_absent_other_subcommands_degrade(tmp_path):
    # exports/resolve/etc. on a repo with no graph must not crash.
    r = run_cli(["resolve", str(tmp_path), "Whatever"])
    assert r.returncode == 0
    assert json.loads(r.stdout)["exists"] is False
