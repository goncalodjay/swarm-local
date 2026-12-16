from pathlib import Path

from . import events


def audit_dir(state_dir):
    return Path(state_dir) / "audit"


def log_error(state_dir, message):
    try:
        directory = audit_dir(state_dir)
        directory.mkdir(parents=True, exist_ok=True)
        with (directory / "audit.log").open("a", encoding="utf-8") as handle:
            handle.write(f"{events.now_utc_ms()} {message}\n")
    except OSError:
        pass
