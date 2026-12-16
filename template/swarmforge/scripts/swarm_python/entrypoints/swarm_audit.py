#!/usr/bin/env python3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import json
import os

from swarm_python.audit import events, pricing, store


def resolve_state_dir(argv):
    state = None
    rest = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--state-dir" and i + 1 < len(argv):
            state = argv[i + 1]
            i += 2
        elif arg.startswith("--state-dir="):
            state = arg.split("=", 1)[1]
            i += 1
        else:
            rest.append(arg)
            i += 1
    if not state:
        state = os.environ.get("SWARMFORGE_STATE_DIR")
    if not state:
        state = str(Path.cwd() / ".swarmforge")
    return Path(state), rest


def run_record(state_dir):
    try:
        raw = sys.stdin.read()
    except Exception as exc:
        store.log_error(state_dir, f"record stdin failed: {exc}")
        return 0
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        store.log_error(state_dir, f"record invalid json: {exc}")
        return 0
    try:
        store.record_event(state_dir, payload)
    except events.EventError as exc:
        store.log_error(state_dir, f"record invalid event: {exc}")
        return 0
    except Exception as exc:
        store.log_error(state_dir, f"record storage failed: {exc}")
        try:
            store.spool_pending(state_dir, raw)
        except Exception as spool_exc:
            store.log_error(state_dir, f"record spool failed: {spool_exc}")
        return 0
    try:
        store.drain_pending(state_dir)
    except Exception as exc:
        store.log_error(state_dir, f"record drain failed: {exc}")
    return 0


def run_drain(state_dir):
    try:
        store.drain_pending(state_dir)
    except Exception as exc:
        store.log_error(state_dir, f"drain failed: {exc}")
    return 0


def run_refresh(state_dir):
    try:
        return 0 if pricing.refresh_pricing(state_dir) else 1
    except Exception as exc:
        store.log_error(state_dir, f"refresh-pricing failed: {exc}")
        return 1


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    state_dir, rest = resolve_state_dir(args)
    if not rest:
        return 2
    command = rest[0]
    if command == "record":
        return run_record(state_dir)
    if command == "drain":
        return run_drain(state_dir)
    if command == "refresh-pricing":
        return run_refresh(state_dir)
    return 2


if __name__ == "__main__":
    sys.exit(main())
