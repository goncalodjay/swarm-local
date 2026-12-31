"""Team detection and role routing for quad and numbered lane teams."""
import re
from pathlib import Path

QUAD = "quad"
LANES = "lanes"
MAX_LANES = 3

ROUTES = {
    QUAD: {
        "specifier": frozenset({"coder"}),
        "coder": frozenset({"reviewer"}),
        "reviewer": frozenset({"coder", "architect"}),
        "architect": frozenset({"coder", "specifier"}),
    },
    LANES: {
        "specifier": frozenset(
            f"{kind}-{lane}" for lane in range(1, MAX_LANES + 1) for kind in ("coder", "reviewer")
        ),
    },
}
for _lane in range(1, MAX_LANES + 1):
    ROUTES[LANES][f"coder-{_lane}"] = frozenset({f"reviewer-{_lane}", "specifier"})
    ROUTES[LANES][f"reviewer-{_lane}"] = frozenset({f"coder-{_lane}", "specifier"})

# El rol que implementa y el rol que cierra una feature en el equipo clásico.
IMPLEMENTER = {QUAD: "coder"}
CLOSER = {QUAD: "architect"}
WEB_ROLES = {QUAD: frozenset({"specifier", "architect"})}
HOLDER = {
    QUAD: {
        "coding": "coder",
        "review": "reviewer",
        "arch": "architect",
        "awaiting_merge": "architect",
    },
}

_LANE_ROLE_RE = re.compile(r"^(coder|reviewer)-([1-9][0-9]*)$")


def lane_of(name) -> int | None:
    """Lane number of a canonical coder-N/reviewer-N role, else None."""
    if not isinstance(name, str):
        return None
    match = _LANE_ROLE_RE.fullmatch(name)
    if match is None:
        return None
    lane = int(match.group(2))
    return lane if 1 <= lane <= MAX_LANES else None


def role_type(name) -> str:
    """Base role used for prompts and permissions; unknown names stay unchanged."""
    lane = lane_of(name)
    return name.split("-", 1)[0] if lane is not None else name


def team_of(role_names) -> str:
    names = set(role_names)
    if any(lane_of(name) is not None for name in names):
        return LANES
    return QUAD


def current_team() -> str:
    """Team of the running swarm, from roles.tsv; QUAD when it cannot be read."""
    from .handoff.roles import role_rows
    try:
        return team_of(row[0] for row in role_rows() if row and row[0])
    except (SystemExit, OSError):
        return QUAD


def routes(team: str) -> dict:
    return ROUTES.get(team, ROUTES[QUAD])


def conf_roles(config_file) -> list:
    """Expanded role names of a swarmforge.conf; [] when unreadable."""
    try:
        lines = Path(config_file).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    lane_count = None
    windows = []
    for raw in lines:
        fields = raw.strip().split()
        if not fields:
            continue
        if fields[0] == "lanes" and len(fields) == 2 and fields[1].isdigit():
            lane_count = int(fields[1])
        elif fields[0] == "window" and len(fields) > 1:
            windows.append(fields[1])
    if lane_count not in range(1, MAX_LANES + 1) or not {"coder", "reviewer"} <= set(windows):
        return windows
    roles = []
    expanded = False
    for role in windows:
        if role in ("coder", "reviewer"):
            if not expanded:
                for lane in range(1, lane_count + 1):
                    roles.extend((f"coder-{lane}", f"reviewer-{lane}"))
                expanded = True
        else:
            roles.append(role)
    return roles


def team_of_conf(config_file) -> str:
    """Team of a swarmforge.conf; QUAD when unreadable."""
    return team_of(conf_roles(config_file))
