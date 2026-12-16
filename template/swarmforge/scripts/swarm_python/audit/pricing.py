import json
import math
import os
import secrets
import threading
import urllib.request
from pathlib import Path

from .events import now_utc_ms
from .log import audit_dir, log_error

DEFAULTS_FILE = Path(__file__).with_name("pricing_defaults.json")
MODELS_DEV_URL = "https://models.dev/api.json"
USER_AGENT = "swarmforge-audit/1.0"
RATE_FIELDS = ("input", "output", "cache_read", "cache_write")


def _rate(value):
    if (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    ):
        return float(value)
    return None


def _clean_rates(entry):
    if not isinstance(entry, dict):
        return {}
    cleaned = {}
    for field in RATE_FIELDS:
        if field in entry:
            value = _rate(entry[field])
            if value is not None:
                cleaned[field] = value
    return cleaned


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def load_rates(state_dir):
    rates = {}
    defaults = _read_json(DEFAULTS_FILE)
    if isinstance(defaults, dict) and isinstance(defaults.get("models"), dict):
        for model, entry in defaults["models"].items():
            if isinstance(model, str) and model:
                cleaned = _clean_rates(entry)
                if cleaned:
                    rates[model] = cleaned
    snapshot = _read_json(audit_dir(state_dir) / "pricing.json")
    if isinstance(snapshot, dict) and isinstance(snapshot.get("models"), dict):
        for model, entry in snapshot["models"].items():
            if isinstance(model, str) and model:
                cleaned = _clean_rates(entry)
                if cleaned:
                    rates[model] = cleaned
    override = _read_json(audit_dir(state_dir) / "pricing.override.json")
    if isinstance(override, dict) and isinstance(override.get("models"), dict):
        for model, entry in override["models"].items():
            if isinstance(model, str) and model:
                cleaned = _clean_rates(entry)
                if cleaned:
                    rates.setdefault(model, {}).update(cleaned)
    return rates


def rate_for(state_dir, model):
    if not isinstance(model, str) or not model:
        return None
    rate = load_rates(state_dir).get(model)
    if not rate or "input" not in rate or "output" not in rate:
        return None
    return rate


def estimate_cost(state_dir, model, usage):
    rate = rate_for(state_dir, model)
    if rate is None or not isinstance(usage, dict):
        return None
    values = {}
    any_present = False
    for field in ("input", "cache_read", "cache_write", "thinking", "output"):
        value = usage.get(field)
        if value is None:
            values[field] = 0
        else:
            any_present = True
            values[field] = value
    if not any_present:
        return None
    total = (
        values["input"] * rate["input"]
        + values["cache_read"] * rate.get("cache_read", 0)
        + values["cache_write"] * rate.get("cache_write", 0)
        + (values["output"] + values["thinking"]) * rate["output"]
    )
    return total / 1_000_000


def resolve_cost(state_dir, model, usage, reported_cost):
    if reported_cost is not None:
        return float(reported_cost), "reported"
    cost = estimate_cost(state_dir, model, usage)
    if cost is None:
        return None, "unknown"
    return cost, "estimated"


def _extract_models(payload):
    if not isinstance(payload, dict):
        raise ValueError("pricing response is not an object")
    anthropic = payload.get("anthropic")
    if not isinstance(anthropic, dict):
        providers = payload.get("providers")
        if isinstance(providers, dict):
            anthropic = providers.get("anthropic")
    if not isinstance(anthropic, dict):
        raise ValueError("pricing response lacks the anthropic provider")
    raw_models = anthropic.get("models")
    if not isinstance(raw_models, dict):
        raise ValueError("pricing response lacks anthropic models")
    models = {}
    for model_id, entry in raw_models.items():
        if not isinstance(model_id, str) or not model_id or not isinstance(entry, dict):
            continue
        cost = entry.get("cost")
        if not isinstance(cost, dict):
            continue
        input_rate = _rate(cost.get("input"))
        output_rate = _rate(cost.get("output"))
        if input_rate is None or output_rate is None:
            continue
        rates = {"input": input_rate, "output": output_rate}
        for field in ("cache_read", "cache_write"):
            value = _rate(cost.get(field))
            if value is not None:
                rates[field] = value
        models[model_id] = rates
    if not models:
        raise ValueError("pricing response has no usable anthropic models")
    return models


def _atomic_write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def refresh_pricing(state_dir, url=None, timeout=5):
    target_url = url or os.environ.get("SWARMFORGE_PRICING_URL") or MODELS_DEV_URL
    try:
        request = urllib.request.Request(
            target_url,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = getattr(response, "status", None)
            if status is not None and status >= 400:
                raise ValueError(f"pricing endpoint returned HTTP {status}")
            body = response.read()
        payload = json.loads(body.decode("utf-8"))
        models = _extract_models(payload)
        snapshot = {
            "schema_version": 1,
            "source": MODELS_DEV_URL,
            "fetched_at": now_utc_ms(),
            "models": models,
        }
        _atomic_write_json(audit_dir(state_dir) / "pricing.json", snapshot)
        return True
    except Exception as exc:
        log_error(state_dir, f"pricing refresh failed: {exc}")
        return False


def _refresh_safely(state_dir):
    try:
        refresh_pricing(state_dir)
    except Exception as exc:
        log_error(state_dir, f"pricing refresh failed: {exc}")


def start_background_refresh(state_dir):
    thread = threading.Thread(
        target=_refresh_safely,
        args=(state_dir,),
        name="audit-pricing-refresh",
        daemon=True,
    )
    thread.start()
    return thread
