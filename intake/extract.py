"""Read a source row through the configured column mapping."""
from __future__ import annotations

import json
import re


def _loads(text):
    """JSON text as data, or None. Text nested too deep to read is not read."""
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return None


def pick(row: dict, path: str | None):
    """A column, or a dotted path inside a struct or JSON column. A number picks from a list, counting back from the end
    when negative: `request.messages.-1.content` is the last message."""
    if not path:
        return None
    node = row
    for part in path.split("."):
        if isinstance(node, str):
            node = _loads(node)
        if isinstance(node, dict):
            node = node.get(part)
        elif isinstance(node, (list, tuple)) and re.fullmatch(r"-?[0-9]{1,6}", part):
            node = node[int(part)] if -len(node) <= int(part) < len(node) else None
        else:
            return None
        if node is None:
            return None
    return node


def as_list(value) -> list:
    if value is None:
        return []
    if isinstance(value, str):
        read = _loads(value)
        value = read if isinstance(read, (list, dict)) else [] if value.strip() in ("", "null") else [value]
    return [v for v in value if v is not None] if isinstance(value, (list, tuple)) else [value]


def as_text(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        for k in ("text", "content", "answer", "message", "value"):
            if isinstance(value, dict) and isinstance(value.get(k), str):
                return value[k]
        return json.dumps(value, default=str)
    return str(value)


def mapped(row: dict, mapping: dict) -> dict:
    return {field: pick(row, path) for field, path in (mapping or {}).items()}


def suggest_mapping(columns: list[dict], wanted: dict) -> dict:
    """Guess which source column feeds each Arbiter field, from the real column names."""
    names = [c["name"] for c in columns]
    lower = {n.lower(): n for n in names}
    hints = {
        "trace_id": ["trace_id", "traceid", "request_id", "id"], "time": ["request_time", "timestamp", "event_time", "created_at", "time", "start_time"],
        "conversation_id": ["conversation_id", "session_id", "thread_id", "chat_id"], "person": ["user", "user_email", "user_name", "created_by", "user_id", "principal", "requester"],
        "channel": ["channel", "source", "client", "surface"], "question": ["question", "request", "prompt", "input", "user_message"],
        "answer": ["answer", "response", "output", "final_answer"], "cited_assets": ["cited_assets", "citations", "sources", "assets"],
        "status": ["status", "state", "result_status"], "error": ["error", "error_message", "error_code"],
        "duration_ms": ["duration_ms", "execution_duration_ms", "latency_ms", "duration"], "tool_calls": ["tool_calls", "tools", "spans", "events"],
        "agent": ["agent", "agent_name", "delegated_agent", "space_id"], "sql": ["sql", "query", "statement", "generated_sql"],
        "annotation_id": ["annotation_id", "assessment_id", "id"], "value": ["value", "rating", "feedback", "thumb", "assessment"],
        "action": ["action_name", "action", "event_name"], "asset": ["asset", "table_name", "full_name", "table"],
        "change_type": ["change_type", "operation", "event_type"], "detail": ["detail", "details", "operation_parameters", "message"], "team": ["team", "department", "group", "org_unit"],
    }
    out = {}
    for field, default in wanted.items():
        top = (default or "").split(".")[0]
        if top.lower() in lower:
            out[field] = lower[top.lower()] + (default[len(top):] if default else "")
            continue
        out[field] = next((lower[h] for h in hints.get(field, []) if h in lower), "")
    return out
