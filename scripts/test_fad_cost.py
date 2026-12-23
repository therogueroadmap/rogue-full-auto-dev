import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import fad_cost  # noqa: E402
from transcript_fixtures import write_agent, write_parent  # noqa: E402

HOME_FX = Path(__file__).parent / "fixtures" / "transcripts"
rates = fad_cost.load_rates()


def test_transcript_cost_dedup_and_nested():
    r = fad_cost.tramo_cost("r1", HOME_FX, rates)
    assert r["cost_source"] == "transcript"
    assert r["cost_usd"] == pytest.approx(0.013 + 0.0074)
    assert r["tokens_transcript"] == 13500 + 1200 + 20
    assert r["peak_context"] == 13000 and r["peak_context_nested"] == 1100
    assert r["session_id"] == "sess-1" and r["unpriced_messages"] == 1


def test_unrelated_agent_not_counted():
    assert fad_cost.descendants(fad_cost.find_transcript("r1", HOME_FX)) == \
        [fad_cost.find_transcript("i1", HOME_FX)]


def test_missing_transcript_estimates_or_unavailable():
    e = fad_cost.tramo_cost("nope", HOME_FX, rates, model="sonnet", tokens=100000)
    assert e == {**e, "cost_usd": pytest.approx(0.2), "cost_source": "estimate"}
    u = fad_cost.tramo_cost("nope", HOME_FX, rates)
    assert u["cost_usd"] is None and u["cost_source"] == "unavailable"


def test_parent_context_reads_last_usage():
    assert fad_cost.parent_context("sess-1", HOME_FX) == 44000
    assert fad_cost.parent_context("missing", HOME_FX) is None


def test_claude_home_env(monkeypatch, tmp_path):
    monkeypatch.setenv("FAD_CLAUDE_HOME", str(tmp_path))
    assert fad_cost.claude_home() == tmp_path


def test_all_unknown_models_degrade_instead_of_zero_cost():
    u = fad_cost.tramo_cost("u1", HOME_FX, rates)
    assert u["cost_usd"] is None and u["cost_source"] == "unavailable"
    assert u["unpriced_messages"] == 1 and u["tokens_transcript"] == 1000
    e = fad_cost.tramo_cost("u1", HOME_FX, rates, model="sonnet", tokens=100000)
    assert e["cost_usd"] == pytest.approx(0.2) and e["cost_source"] == "estimate"


IMPL, REV, RUNNER = "rogue-workflow:implementer", "rogue-workflow:reviewer",     "rogue-full-auto-dev:ticket-runner"


def tree(home, finished=True):
    write_agent(home, "lv", agent_type=RUNNER, finished=finished)
    for aid, typ in (("i-a", IMPL), ("i-b", IMPL), ("r-a", REV), ("r-b", REV)):
        write_agent(home, aid, parent="lv", agent_type=typ)
    write_agent(home, "g1", parent="i-a", agent_type="rogue-workflow:fix-agent")  # grandchild
    write_agent(home, "other", agent_type=IMPL)                                   # unrelated


def test_descendant_types_counts_by_suffix(tmp_path):
    tree(tmp_path)
    assert fad_cost.descendant_types("lv", tmp_path) ==         {"implementer": 2, "reviewer": 2, "other": 1, "finished": True}


def test_descendant_types_finished_flag(tmp_path):
    tree(tmp_path / "a", finished=False)
    assert fad_cost.descendant_types("lv", tmp_path / "a")["finished"] is False
    tree(tmp_path / "b", finished=None)            # key missing => treated as finished
    assert fad_cost.descendant_types("lv", tmp_path / "b")["finished"] is True


def test_descendant_types_without_transcript_is_none(tmp_path):
    assert fad_cost.descendant_types("nope", tmp_path) is None


def test_descendant_types_unreadable_child_meta(tmp_path):
    tree(tmp_path)
    p = write_agent(tmp_path, "bad", parent="lv", agent_type=REV)
    p.with_name("agent-bad.meta.json").write_text("{not json", encoding="utf-8")
    write_agent(tmp_path, "notype", parent="lv", agent_type=IMPL)
    meta = p.with_name("agent-notype.meta.json")
    meta.write_text(json.dumps({"parentAgentId": "lv"}), encoding="utf-8")
    out = fad_cost.descendant_types("lv", tmp_path)
    assert out["other"] == 2 and out["implementer"] == 2 and out["reviewer"] == 2


def test_parent_context_info():
    assert fad_cost.parent_context_info("sess-1", HOME_FX) ==         {"context": 44000, "model": "claude-opus-x"}
    assert fad_cost.parent_context_info("missing", HOME_FX) is None
    assert fad_cost.parent_context("sess-1", HOME_FX) == 44000


def test_context_window_resolution(tmp_path):
    assert rates["context_windows"]["models"] == {"claude-opus-5-5": 1000000, "claude-sonnet-5-5": 1000000}
    assert rates["context_windows"]["default"] == 200000
    assert fad_cost.context_window("claude-opus-5-5", None, rates) == 1000000
    assert fad_cost.context_window("claude-opus-5-5[1m]", None, rates) == 1000000
    assert fad_cost.context_window(None, None, rates) == 200000
    assert fad_cost.context_window("claude-opus-5-5[1m]", 300000, rates) == 300000
    assert fad_cost.context_window("x", None, {"models": {}}) == 200000


def test_context_window_source():
    src = fad_cost.context_window_source
    empty = {"models": {}}
    cases = [
        ("claude-opus-5-5", None, rates, "model", 1000000),
        ("claude-sonnet-5-5", None, rates, "model", 1000000),
        ("claude-opus-5-5-20261201", None, rates, "model", 1000000),
        ("claude-opus-5", None, rates, "default", 200000),
        ("claude-haiku-5-5", None, rates, "default", 200000),
        ("claude-haiku-5-5[1m]", None, rates, "suffix", 1000000),
        (None, None, rates, "default", 200000),
        ("claude-opus-5-5[1m]", 300000, rates, "config", 300000),
        ("claude-opus-5-5", 300000, rates, "config", 300000),
        (None, 300000, rates, "config", 300000),
        ("x", None, empty, "default", 200000),
        ("x[1m]", None, empty, "default", 200000),
    ]
    for model, configured, rates_, label, size in cases:
        assert src(model, configured, rates_) == label
        assert fad_cost.context_window(model, configured, rates_) == size


def test_write_parent_fixture(tmp_path):
    write_parent(tmp_path, "sp", "claude-opus-5-5", 160000)
    assert fad_cost.parent_context_info("sp", tmp_path) ==         {"context": 160000, "model": "claude-opus-5-5"}


def test_model_window_longest_prefix():
    rates = {"context_windows": {"models": {"claude-opus": 200000, "claude-opus-5-5": 1000000}, "default": 200000}}
    model = "claude-opus-5-5-20261201"
    assert fad_cost.context_window(model, None, rates) == 1000000
    assert fad_cost.context_window_source(model, None, rates) == "model"
