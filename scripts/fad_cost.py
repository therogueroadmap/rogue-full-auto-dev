#!/usr/bin/env python3
"""Cost and context peak of a FAD tramo, computed from Claude Code transcripts.

Method taken from coste_ttl.py (exp. 1, -0.4% vs stream-json): per-message cost
from `usage`, deduplicated by `message.id` (streaming repeats the same message).
Transcripts live in `<home>/projects/<slug>/<session-id>/subagents/agent-<id>.jsonl`
with an `agent-<id>.meta.json` (`parentAgentId`, ...). Stdlib only.
"""
import glob
import json
import os
from pathlib import Path

_RATES_PATH = Path(__file__).parent / "fad_rates.json"


def load_rates(path=None):
    p = Path(path) if path else _RATES_PATH
    return json.loads(p.read_text(encoding="utf-8"))


def claude_home():
    for var in ("FAD_CLAUDE_HOME", "CLAUDE_CONFIG_DIR"):
        v = os.environ.get(var)
        if v:
            return Path(v)
    return Path.home() / ".claude"


def find_transcript(agent_id, home):
    pattern = os.path.join(glob.escape(str(home)), "projects", "*", "*", "subagents",
                           "agent-%s.jsonl" % glob.escape(agent_id))
    hits = sorted(glob.glob(pattern))
    return Path(hits[0]) if hits else None


def _agent_id(path):
    return path.name[len("agent-"):-len(".jsonl")]


def _parent_of(path):
    meta = path.with_name(path.name[:-len(".jsonl")] + ".meta.json")
    try:
        return json.loads(meta.read_text(encoding="utf-8", errors="replace")).get("parentAgentId")
    except (OSError, ValueError, AttributeError):
        return None


def descendants(transcript):
    """Transcripts in the same folder whose parentAgentId chain leads to this agent."""
    root = _agent_id(transcript)
    parents = {}
    for p in sorted(transcript.parent.glob("agent-*.jsonl")):
        if p != transcript:
            parents[_agent_id(p)] = (p, _parent_of(p))
    out = []
    for aid, (p, _) in parents.items():
        seen, cur = set(), aid
        while cur in parents and cur not in seen:
            seen.add(cur)
            cur = parents[cur][1]
            if cur == root:
                out.append(p)
                break
    return out


def _messages(path):
    """Yield (session_id, message) for lines whose message has id and usage."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    for line in text.splitlines():
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        msg = obj.get("message") if isinstance(obj, dict) else None
        if isinstance(msg, dict) and msg.get("id") and isinstance(msg.get("usage"), dict):
            yield obj.get("sessionId"), msg


def _ctx(u):
    return (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) \
        + (u.get("cache_creation_input_tokens") or 0)


def _rate(rates, model):
    for key, val in rates["models"].items():
        if key in (model or ""):
            return val
    return None


def _msg_cost(rates, rate, u):
    mult = rates.get("cache_write_multiplier", {})
    cc = u.get("cache_creation") if isinstance(u.get("cache_creation"), dict) else {}
    e5 = cc.get("ephemeral_5m_input_tokens")
    e1 = cc.get("ephemeral_1h_input_tokens")
    if e5 is None and e1 is None:
        e5, e1 = u.get("cache_creation_input_tokens") or 0, 0
    e5, e1 = e5 or 0, e1 or 0
    inp = rate["input"]
    return ((u.get("input_tokens") or 0) * inp
            + (u.get("output_tokens") or 0) * rate["output"]
            + (u.get("cache_read_input_tokens") or 0) * rate["cache_read"]
            + e5 * inp * mult.get("5m", 1.25)
            + e1 * inp * mult.get("1h", 2.0)) / 1e6


def tramo_cost(agent_id, home, rates, model=None, tokens=None):
    tr = find_transcript(agent_id, home)
    if tr is None:
        rate = _rate(rates, model) if model else None
        if tokens is not None and rate is not None:
            cost, src = tokens * rate["input"] / 1e6, "estimate"
        else:
            cost, src = None, "unavailable"
        return {"cost_usd": cost, "cost_source": src, "tokens_transcript": None,
                "peak_context": None, "peak_context_nested": None,
                "session_id": None, "unpriced_messages": 0}
    # id -> (is_root, message); the last appearance wins
    by_id, session_id = {}, None
    for is_root, path in [(True, tr)] + [(False, d) for d in descendants(tr)]:
        for sid, msg in _messages(path):
            if is_root and session_id is None and sid:
                session_id = sid
            by_id[msg["id"]] = (is_root, msg)
    if session_id is None:
        session_id = tr.parent.parent.name
    cost, toks, unpriced = 0.0, 0, 0
    peak = nested = None
    for is_root, msg in by_id.values():
        u = msg["usage"]
        toks += _ctx(u) + (u.get("output_tokens") or 0)
        c = _ctx(u)
        if is_root:
            peak = c if peak is None else max(peak, c)
        else:
            nested = c if nested is None else max(nested, c)
        rate = _rate(rates, msg.get("model"))
        if rate is None:
            unpriced += 1
        else:
            cost += _msg_cost(rates, rate, u)
    src = "transcript"
    if by_id and unpriced == len(by_id):
        # no message could be priced: same degradation as a missing transcript
        rate = _rate(rates, model) if model else None
        if tokens is not None and rate is not None:
            cost, src = tokens * rate["input"] / 1e6, "estimate"
        else:
            cost, src = None, "unavailable"
    return {"cost_usd": cost, "cost_source": src, "tokens_transcript": toks,
            "peak_context": peak, "peak_context_nested": nested,
            "session_id": session_id, "unpriced_messages": unpriced}


def parent_context_info(session_id, home):
    """Context and model of the last message with usage in the parent session transcript."""
    pattern = os.path.join(glob.escape(str(home)), "projects", "*",
                           "%s.jsonl" % glob.escape(session_id))
    hits = sorted(glob.glob(pattern))
    if not hits:
        return None
    last = None
    for _, msg in _messages(Path(hits[0])):
        last = msg
    if not last:
        return None
    return {"context": _ctx(last["usage"]), "model": last.get("model")}


def parent_context(session_id, home):
    info = parent_context_info(session_id, home)
    return info["context"] if info else None


def _model_window(model, cw):
    """Window of the longest model prefix matching `model`, else None."""
    if not model:
        return None
    best = None
    for prefix, size in (cw.get("models") or {}).items():
        if model.startswith(prefix) and (best is None or len(prefix) > len(best[0])):
            best = (prefix, size)
    return best[1] if best else None


def context_window(model, configured, rates):
    """Window in tokens: configured value, else model prefix match, else suffix match, else the default."""
    if configured is not None:
        return configured
    cw = rates.get("context_windows") or {}
    size = _model_window(model, cw)
    if size is not None:
        return size
    for suffix, size in (cw.get("suffixes") or {}).items():
        if model and model.endswith(suffix):
            return size
    return cw.get("default", 200000)


def context_window_source(model, configured, rates):
    """How the window was resolved: config, model, suffix or default."""
    if configured is not None:
        return "config"
    cw = rates.get("context_windows") or {}
    if _model_window(model, cw) is not None:
        return "model"
    for suffix in (cw.get("suffixes") or {}):
        if model and model.endswith(suffix):
            return "suffix"
    return "default"


def _agent_type(path):
    meta = path.with_name(path.name[:-len(".jsonl")] + ".meta.json")
    try:
        data = json.loads(meta.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None
    t = data.get("agentType") if isinstance(data, dict) else None
    return t if isinstance(t, str) else None


def descendant_types(agent_id, home):
    """Count descendants of an agent by type, plus its own `finished` flag (default True)."""
    tr = find_transcript(agent_id, home)
    if tr is None:
        return None
    out = {"implementer": 0, "reviewer": 0, "other": 0}
    for d in descendants(tr):
        t = _agent_type(d) or ""
        out["implementer" if t.endswith("implementer")
            else "reviewer" if t.endswith("reviewer") else "other"] += 1
    meta = tr.with_name(tr.name[:-len(".jsonl")] + ".meta.json")
    try:
        data = json.loads(meta.read_text(encoding="utf-8", errors="replace"))
        fin = data.get("finished", True) if isinstance(data, dict) else True
    except (OSError, ValueError):
        fin = True
    out["finished"] = fin if isinstance(fin, bool) else True
    return out
