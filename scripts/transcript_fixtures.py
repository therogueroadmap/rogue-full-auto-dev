"""Test helpers: write synthetic Claude Code transcripts under a temporary home."""
import json
from pathlib import Path


def write_agent(home, agent_id, *, parent=None, agent_type="general-purpose", finished=None,
                session="sess-x", project="proj-x", model="claude-sonnet-x", usage=None):
    d = Path(home) / "projects" / project / session / "subagents"
    d.mkdir(parents=True, exist_ok=True)
    msg = {"id": "m-%s" % agent_id, "model": model,
           "usage": usage if usage is not None else {"input_tokens": 100, "output_tokens": 10}}
    path = d / ("agent-%s.jsonl" % agent_id)
    path.write_text(json.dumps({"sessionId": session, "type": "assistant", "message": msg}) + "\n",
                    encoding="utf-8")
    meta = {"agentType": agent_type}
    if parent:
        meta["parentAgentId"] = parent
    if finished is not None:
        meta["finished"] = finished
    path.with_name("agent-%s.meta.json" % agent_id).write_text(json.dumps(meta), encoding="utf-8")
    return path


def write_parent(home, session_id, model, context, project="proj-x"):
    d = Path(home) / "projects" / project
    d.mkdir(parents=True, exist_ok=True)
    msg = {"id": "p-%s" % session_id, "model": model,
           "usage": {"input_tokens": context, "output_tokens": 1}}
    path = d / ("%s.jsonl" % session_id)
    path.write_text(json.dumps({"sessionId": session_id, "type": "assistant", "message": msg}) + "\n",
                    encoding="utf-8")
    return path
