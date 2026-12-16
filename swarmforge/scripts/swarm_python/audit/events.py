import math
from datetime import datetime, timedelta, timezone


class EventError(ValueError):
    pass


USAGE_FIELDS = {
    "input": "input",
    "cacheRead": "cache_read",
    "cacheWrite": "cache_write",
    "thinking": "thinking",
    "output": "output",
}


def now_utc_ms():
    now = datetime.now(timezone.utc)
    return format_timestamp(now)


def format_timestamp(dt):
    dt = dt.astimezone(timezone.utc)
    return f"{dt:%Y-%m-%dT%H:%M:%S}.{dt.microsecond // 1000:03d}Z"


def _parse_timestamp(value, field):
    if not isinstance(value, str) or not value.strip():
        raise EventError(f"{field} must be an ISO-8601 timestamp")
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise EventError(f"{field} is not a valid timestamp: {value!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _is_finite_number(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _required_string(data, field):
    value = data.get(field)
    if not isinstance(value, str) or value == "":
        raise EventError(f"{field} must be a non-empty string")
    return value


def _optional_text(data, field):
    value = data.get(field)
    if value is None:
        return None
    if not isinstance(value, str):
        raise EventError(f"{field} must be a string or null")
    return value


def _optional_int(data, field, minimum=0):
    value = data.get(field)
    if value is None:
        return None
    if not _is_int(value) or value < minimum:
        raise EventError(f"{field} must be an integer >= {minimum}")
    return value


def _normalize_usage(raw):
    usage = {key: None for key in USAGE_FIELDS.values()}
    if raw is None:
        return usage
    if not isinstance(raw, dict):
        raise EventError("usage must be an object")
    for source_key, target_key in USAGE_FIELDS.items():
        value = raw.get(source_key)
        if value is None:
            continue
        if not _is_int(value) or value < 0:
            raise EventError(f"usage.{source_key} must be an integer >= 0")
        usage[target_key] = value
    return usage


def _reported_cost(data):
    if data.get("costSource") != "reported":
        return None
    cost = data.get("cost")
    if not _is_finite_number(cost):
        return None
    return float(cost)


def _optional_state(data, field):
    value = data.get(field)
    if value is None:
        return "completed"
    if value not in ("completed", "error"):
        raise EventError(f"{field} must be 'completed' or 'error'")
    return value


def _optional_string(data, field):
    value = data.get(field)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise EventError(f"{field} must be a string")
    return value


def _normalize_tool(raw):
    if not isinstance(raw, dict):
        raise EventError("tools entries must be objects")
    return {
        "call_id": _optional_string(raw, "callId"),
        "name": _optional_string(raw, "name"),
        "state": _optional_state(raw, "state"),
        "input": _optional_text(raw, "input"),
        "output": _optional_text(raw, "output"),
        "duration_ms": _optional_int(raw, "durationMs"),
    }


def _normalize_tools(raw):
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise EventError("tools must be a list")
    return [_normalize_tool(item) for item in raw]


def _normalize_subagent(raw):
    if not isinstance(raw, dict):
        raise EventError("subAgents entries must be objects")
    return {
        "call_id": _optional_string(raw, "callId"),
        "name": _optional_string(raw, "name"),
        "description": _optional_string(raw, "description"),
        "provider": _optional_string(raw, "provider"),
        "model": _optional_string(raw, "model"),
        "status": _optional_state(raw, "status"),
        "prompt": _optional_text(raw, "prompt"),
        "response": _optional_text(raw, "response"),
        "usage": _normalize_usage(raw.get("usage")),
        "reported_cost": _reported_cost(raw),
        "duration_ms": _optional_int(raw, "durationMs"),
    }


def _normalize_subagents(raw):
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise EventError("subAgents must be a list")
    return [_normalize_subagent(item) for item in raw]


def normalize_event(data):
    if not isinstance(data, dict):
        raise EventError("event must be a JSON object")
    if data.get("event") != "turn.completed":
        raise EventError("event must be 'turn.completed'")
    version = data.get("version")
    if not _is_int(version) or version != 1:
        raise EventError("version must be 1")

    role = data.get("role")
    if role is None or role == "":
        role = "unknown"
    elif not isinstance(role, str):
        raise EventError("role must be a string")
    status = data.get("status")
    if status is None:
        status = "success"
    elif status not in ("success", "error"):
        raise EventError("status must be 'success' or 'error'")

    started = _parse_timestamp(data.get("startedAt"), "startedAt")
    finished = _parse_timestamp(data.get("finishedAt"), "finishedAt")
    duration = _optional_int(data, "durationMs")
    if duration is None:
        duration = max(0, (finished - started) // timedelta(milliseconds=1))

    cwd = _optional_string(data, "cwd")
    usage = _normalize_usage(data.get("usage"))
    return {
        "event": "turn.completed",
        "version": 1,
        "role": role,
        "agent": _required_string(data, "agent"),
        "provider": _required_string(data, "provider"),
        "model": _required_string(data, "model"),
        "session_id": _required_string(data, "sessionId"),
        "turn_id": _required_string(data, "turnId"),
        "status": status,
        "started_at": format_timestamp(started),
        "finished_at": format_timestamp(finished),
        "duration_ms": duration,
        "cwd": cwd,
        "system_prompt": _optional_text(data, "systemPrompt"),
        "user_input": _optional_text(data, "userInput"),
        "output": _optional_text(data, "output"),
        "usage": usage,
        "reported_cost": _reported_cost(data),
        "tools": _normalize_tools(data.get("tools")),
        "sub_agents": _normalize_subagents(data.get("subAgents")),
    }
