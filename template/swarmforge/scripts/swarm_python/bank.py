"""The bank: skills and subagents each role can use, kept in swarmforge/bank/.

`assignments.tsv` says which role uses what and when. At launch the role's
prompt gets one line per entry, pointing at its file, so every agent CLI can
follow it; CLIs with native skills or subagents also get a copy in their own
folder, named `swarm-<name>` so it never collides with the project's.
"""
import json
import re
import shutil
import sys
from pathlib import Path

PREFIX = "swarm-"
# Marks the copies the swarm made: nothing else is ever removed.
MARKER = ".swarm-bank"

# Where each agent CLI looks for a project's skills.
NATIVE_SKILL_DIRS = {
    "claude": ".claude/skills",
    "codex": ".agents/skills",
    "kiro-cli": ".kiro/skills",
    "opencode": ".opencode/skills",
}


# Where each agent CLI looks for a project's subagents, and the file type.
NATIVE_AGENT_DIRS = {
    "claude": (".claude/agents", ".md"),
    "codex": (".codex/agents", ".toml"),
    "kiro-cli": (".kiro/agents", ".json"),
    "opencode": (".opencode/agents", ".md"),
}

SOURCES = {"skill": "skills/{}/SKILL.md", "agent": "agents/{}.md"}


def assignment_role(role: str) -> str:
    """Tipo de rol usado por las asignaciones, incluidos los carriles numerados."""
    match = re.fullmatch(r"(coder|reviewer)-[1-9][0-9]*", role)
    return match.group(1) if match else role


def role_entries(bank_dir: Path, role: str, kind: str):
    """[(name, source path, when)] of that kind assigned to `role`."""
    assigned_role = assignment_role(role)
    try:
        text = (bank_dir / "assignments.tsv").read_text(encoding="utf-8")
    except OSError:
        return []
    entries = []
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        fields = [field.strip() for field in line.split("\t")]
        if fields[0] != assigned_role or (len(fields) > 1 and fields[1] in SOURCES and fields[1] != kind):
            continue
        valid = len(fields) == 4 and fields[1] in SOURCES
        source = bank_dir / SOURCES[fields[1]].format(fields[2]) if valid else None
        if source is None or not source.is_file():
            print(f"swarmforge: ignoring bank assignment: {line}", file=sys.stderr)
            continue
        entries.append((fields[2], source, fields[3]))
    return entries


def install_native_skills(role_worktree: Path, agent: str, skills):
    """Replace the swarm's copies in the agent's own skill folder."""
    relative = NATIVE_SKILL_DIRS.get(agent)
    if relative is None:
        return
    target = role_worktree / relative
    for marker in target.glob(f"{PREFIX}*/{MARKER}"):
        shutil.rmtree(marker.parent)
    for name, source, _ in skills:
        copy = target / (PREFIX + name)
        if copy.exists():
            continue  # the project's own folder: leave it alone
        shutil.copytree(source.parent, copy)
        # The frontmatter name must match the folder name.
        text = source.read_text(encoding="utf-8")
        text = re.sub(r"(?m)^name:.*$", f"name: {PREFIX}{name}", text, count=1)
        (copy / "SKILL.md").write_text(text, encoding="utf-8")
        (copy / MARKER).write_text("", encoding="utf-8")


def render_agent(agent: str, name: str, source: Path, model: str = "") -> str:
    """A bank subagent in the format of the `agent` CLI. The bank file has a
    `description`, an optional `readonly: true` and the instructions. Without
    `model` it inherits the role's."""
    _, header, body = source.read_text(encoding="utf-8").split("---\n", 2)
    meta = dict(line.split(":", 1) for line in header.splitlines() if ":" in line)
    description = json.dumps(meta["description"].strip(), ensure_ascii=False)
    readonly = meta.get("readonly", "").strip() == "true"
    full_name = PREFIX + name
    if agent == "codex":
        # Codex has no per-agent sandbox: read-only is only the instructions.
        model_line = f"model = {json.dumps(model, ensure_ascii=False)}\n" if model else ""
        return (f"# {MARKER}\nname = \"{full_name}\"\ndescription = {description}\n{model_line}"
                f"developer_instructions = {json.dumps(body.strip(), ensure_ascii=False)}\n")
    if agent == "kiro-cli":
        # kiro-cli 2.x reads JSON only, which has no comments for the marker.
        config = {"name": full_name, "description": meta["description"].strip(),
                  "prompt": f"{body.strip()}\n\n<!-- {MARKER} -->"}
        config["tools"] = ["read", "grep", "glob"] if readonly else ["*"]
        if readonly:
            config["allowedTools"] = config["tools"]
        if model:
            config["model"] = model
        return json.dumps(config, ensure_ascii=False, indent=2) + "\n"
    lines = [f"# {MARKER}", f"description: {description}"]
    if agent == "opencode":
        lines.append("mode: subagent")
        if readonly:
            lines.append("permissions:")
            for action in ("edit", "shell"):
                lines += [f"  - action: {action}", '    resource: "*"', "    effect: deny"]
    else:
        lines.insert(1, f"name: {full_name}")
        if readonly:
            lines.append("tools: Read, Grep, Glob")
    if model:
        lines.append(f"model: {model}")
    return "---\n" + "\n".join(lines) + "\n---\n" + body


def install_native_agents(role_worktree: Path, agent: str, agents, model: str = ""):
    """Replace the swarm's subagent files in the agent CLI's folder."""
    if agent not in NATIVE_AGENT_DIRS:
        return
    relative, suffix = NATIVE_AGENT_DIRS[agent]
    target = role_worktree / relative
    for old in target.glob(f"{PREFIX}*{suffix}"):
        if MARKER in old.read_text(encoding="utf-8", errors="replace"):
            old.unlink()
    for name, source, _ in agents:
        copy = target / (PREFIX + name + suffix)
        if copy.exists():
            continue  # the project's own file: leave it alone
        target.mkdir(parents=True, exist_ok=True)
        copy.write_text(render_agent(agent, name, source, model), encoding="utf-8")


def load_role(bank_dir: Path, role_worktree: Path, role: str, agent: str, model: str = "") -> str:
    """Install what `role` is assigned and return its prompt section ("" when
    it has nothing)."""
    skills = role_entries(bank_dir, role, "skill")
    agents = role_entries(bank_dir, role, "agent")
    install_native_skills(role_worktree, agent, skills)
    install_native_agents(role_worktree, agent, agents, model)
    sections = []
    if skills:
        sections.append("\n".join([
            "# Your Skills", "",
            "Each skill is mandatory at the moment it names: read its file and follow it.", "",
            *(f"- `{name}` ({when}): `{source}`" for name, source, when in skills),
        ]))
    if agents:
        sections.append("\n".join([
            "# Your Subagents", "",
            "Launch each by name. If your CLI cannot, follow its file yourself.", "",
            *(f"- `{PREFIX}{name}` ({when}): `{source}`" for name, source, when in agents),
        ]))
    return "\n\n".join(sections)
