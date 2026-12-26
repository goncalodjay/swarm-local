"""The team the swarm runs: four roles or the duo.

quad: specifier -> coder -> reviewer -> architect -> specifier (the classic cycle).
duo:  specifier (specifier + coder) -> reviewer (reviewer + architect) -> specifier.

The team is not stored anywhere: it is the set of roles in swarmforge.conf
(roles.tsv at runtime). A swarm without a coder and an architect but with a
specifier and a reviewer is the duo; anything else keeps the four-role rules,
so projects that add their own roles behave as before.
"""
from pathlib import Path

QUAD = "quad"
DUO = "duo"

ROUTES = {
    QUAD: {
        "specifier": frozenset({"coder"}),
        "coder": frozenset({"reviewer"}),
        "reviewer": frozenset({"coder", "architect"}),
        "architect": frozenset({"coder", "specifier"}),
    },
    DUO: {
        "specifier": frozenset({"reviewer"}),
        "reviewer": frozenset({"specifier"}),
    },
}

# The role that writes the feature's code, whose worktree must start on the base.
IMPLEMENTER = {QUAD: "coder", DUO: "specifier"}

# The role whose handoff to the specifier closes a feature (the swarm publishes it).
CLOSER = {QUAD: "architect", DUO: "reviewer"}

# The roles that decide how things are built and may read the web.
WEB_ROLES = {QUAD: frozenset({"specifier", "architect"}), DUO: frozenset({"specifier", "reviewer"})}

# Which role holds a feature in each in-progress status.
HOLDER = {
    QUAD: {"coding": "coder", "review": "reviewer", "arch": "architect", "awaiting_merge": "architect"},
    DUO: {"coding": "specifier", "review": "reviewer", "awaiting_merge": "reviewer"},
}


def team_of(role_names) -> str:
    names = set(role_names)
    if "coder" in names or "architect" in names:
        return QUAD
    if {"specifier", "reviewer"} <= names:
        return DUO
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
    """Roles of a swarmforge.conf (its `window` rows); [] when unreadable."""
    try:
        lines = Path(config_file).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    return [line.split()[1] for line in lines
            if line.strip().startswith("window") and len(line.split()) > 1]


def team_of_conf(config_file) -> str:
    """Team of a swarmforge.conf; QUAD when unreadable."""
    return team_of(conf_roles(config_file))
