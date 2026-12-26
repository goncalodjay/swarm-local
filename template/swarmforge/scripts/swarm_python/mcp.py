"""MCP servers the agents start with: only those of swarmforge/mcp.json.

Claude, kiro, codex, opencode and pi can be told so at launch, each in its own
way. The other CLIs load whatever their config lists, so the swarm only warns.
A config file that cannot be read or parsed counts as empty: it never stops a
launch.
"""
import json
import os
import re
from pathlib import Path

try:
    import tomllib
except ImportError:  # Python 3.10
    tomllib = None

ALLOWED_FILE = "mcp.json"
# Agents whose servers cannot be blocked from the command line or the environment.
UNBLOCKABLE_AGENTS = ("copilot", "grok", "hermes")
PI_BUILTINS = ("llama.cpp", "codemode", "tool-search")

_STRING = r'("(?:\\.|[^"\\])*")'


def _read(path: Path) -> str:
    try:
        return Path(path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return ""


def _read_json(path: Path) -> dict:
    """JSON or JSONC: comments and trailing commas are dropped, strings (URLs
    with `//`) are left alone."""
    text = re.sub(_STRING + r"|//[^\n]*|/\*.*?\*/", lambda m: m.group(1) or "", _read(path), flags=re.S)
    text = re.sub(_STRING + r"|,(?=\s*[}\]])", lambda m: m.group(1) or "", text)
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _servers(data: dict, key: str = "mcpServers") -> dict:
    servers = data.get(key)
    return servers if isinstance(servers, dict) else {}


def _toml_server_names(path: Path) -> list[str]:
    text = _read(path)
    if tomllib is not None:
        try:
            return list(_servers(tomllib.loads(text), "mcp_servers"))
        except ValueError:
            return []
    header = r"""(?m)^[ \t]*\[[ \t]*mcp_servers[ \t]*\.[ \t]*(?:"([^"\\]+)"|'([^']+)'|([A-Za-z0-9_-]+))[ \t]*[\].]"""
    return list(dict.fromkeys("".join(groups) for groups in re.findall(header, text)))


def _home(variable: str, *default: str) -> Path:
    value = os.environ.get(variable)
    return Path(value).expanduser() if value else Path.home().joinpath(*default)


def allowed_servers(swarmforge_dir: Path) -> dict:
    """{name: definition} of the project's swarmforge/mcp.json."""
    servers = _servers(_read_json(Path(swarmforge_dir) / ALLOWED_FILE))
    return {name: spec for name, spec in servers.items() if isinstance(spec, dict)}


def claude_config(swarmforge_dir: Path, state_dir: Path, allowed: dict) -> Path:
    """The file for claude's `--mcp-config`, which only reads strict JSON: a
    clean copy when mcp.json is not exactly what was understood from it."""
    source = Path(swarmforge_dir) / ALLOWED_FILE
    try:
        if json.loads(source.read_text(encoding="utf-8"))["mcpServers"] == allowed:
            return source
    except (OSError, ValueError, KeyError, TypeError):
        pass
    copy = Path(state_dir) / ALLOWED_FILE
    copy.write_text(json.dumps({"mcpServers": allowed}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return copy


def codex_blocked(project: Path, allowed: dict) -> list[str]:
    """Servers to disable. Only files codex loads count: it rejects an
    override for a server it has no definition of."""
    names = []
    for config in (_home("CODEX_HOME", ".codex") / "config.toml", Path(project) / ".codex" / "config.toml"):
        names += _toml_server_names(config)
    return [n for n in dict.fromkeys(names) if n not in allowed]


def codex_overrides(names: list[str]) -> list[str]:
    """The `-c` values that disable those servers. A `-c` path splits on dots
    and takes no quotes, so other names go in one inline table, which codex
    merges; it goes first because it replaces what earlier `-c` set."""
    plain = [n for n in names if re.fullmatch(r"[A-Za-z0-9_-]+", n)]
    odd = ",".join(f"{json.dumps(n, ensure_ascii=False)}={{enabled=false}}" for n in names if n not in plain)
    table = [f"mcp_servers={{{odd}}}"] if odd else []
    return table + [f"mcp_servers.{n}.enabled=false" for n in plain]


def opencode_blocked(project: Path, allowed: dict) -> list[str]:
    global_dir = _home("XDG_CONFIG_HOME", ".config") / "opencode"
    files = [global_dir / name for name in ("opencode.json", "opencode.jsonc", "config.json")]
    # ~/.opencode is loaded too, not only the XDG folder.
    files += [folder / name for folder in (Path.home() / ".opencode", Path(project), Path(project) / ".opencode")
              for name in ("opencode.json", "opencode.jsonc")]
    names = []
    for config in files:
        names += _servers(_read_json(config), "mcp")
    return [n for n in dict.fromkeys(names) if n not in allowed]


def pi_args(project: Path, allowed: dict) -> list[str]:
    """pi cannot disable one server: when any is not allowed, start it without
    extensions (its MCP support is one) and add back the rest."""
    agent_dir = _home("PI_CODING_AGENT_DIR", ".pi", "agent")
    servers = {**_servers(_read_json(agent_dir / "mcp.json")),
               **_servers(_read_json(Path(project) / ".pi" / "mcp.json"))}
    if not any(name not in allowed and not (isinstance(spec, dict) and spec.get("enabled") is False)
               for name, spec in servers.items()):
        return []
    args = ["--no-extensions"]
    for name in PI_BUILTINS:
        args += ["-e", f"builtin:{name}"]
    try:
        installed = sorted((agent_dir / "extensions").iterdir())
    except OSError:
        installed = []
    for extension in installed:
        if not extension.name.startswith(".") and (extension.is_dir() or extension.suffix in (".ts", ".js")):
            args += ["-e", str(extension)]
    return args


def kiro_servers(project: Path, allowed: dict) -> dict:
    """The allowed servers as kiro has them configured, else as mcp.json does."""
    own = {}
    for base in (Path.home(), Path(project)):
        own.update(_servers(_read_json(base / ".kiro" / "settings" / "mcp.json")))
    found = {name: own[name] if isinstance(own.get(name), dict) else spec for name, spec in allowed.items()}
    return {name: spec for name, spec in found.items() if spec}


def _hermes_server_names(path: Path) -> list[str]:
    block = re.search(r"(?m)^mcp_servers:[ \t]*(?:#.*)?\n((?:(?:[ \t]+.*|[ \t]*|#.*)(?:\n|$))*)", _read(path))
    if not block:
        return []
    lines = [l for l in block.group(1).splitlines() if l.strip() and not l.lstrip().startswith("#")]
    if not lines:
        return []
    indent = len(lines[0]) - len(lines[0].lstrip())
    return [l.split(":", 1)[0].strip().strip("\"'") for l in lines
            if len(l) - len(l.lstrip()) == indent and ":" in l]


def unblockable_servers(agent: str, project: Path, allowed: dict) -> list[str]:
    """Configured servers the swarm cannot keep away from `agent`."""
    names = []
    if agent == "hermes":
        names = _hermes_server_names(_home("HERMES_HOME", ".hermes") / "config.yaml")
    elif agent == "copilot":
        names = list(_servers(_read_json(_home("COPILOT_HOME", ".copilot") / "mcp-config.json")))
    elif agent == "grok":
        grok = Path.home() / ".grok"
        names = _toml_server_names(grok / "config.toml")
        settings = _read_json(grok / "user-settings.json")
        names += _servers(settings)
        servers = _servers(settings, "mcp").get("servers")
        if isinstance(servers, dict):
            names += servers
        elif isinstance(servers, list):
            names += [str(s.get("id") or s.get("name")) for s in servers if isinstance(s, dict)]
    return [n for n in dict.fromkeys(names) if n not in allowed]
