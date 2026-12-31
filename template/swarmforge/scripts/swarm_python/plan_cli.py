"""`swarm-kura plan ...`: human-facing commands over the feature plan.

Output of `validate` is read by the specifier agent too, so it stays in
English; the other subcommands print Spanish text for the human.
"""
import json
import os
import re
import sys

from . import plan as planlib
from . import plan_lanes
from . import plan_flow
from .handoff.timefmt import now_iso

USAGE = """\
Uso: swarm-kura plan <comando>

  validate                      valida el plan (errores y advertencias)
  show                          muestra el plan y el contexto de cada feature
  status                        muestra el estado de cada feature, en orden
  renumber                      ordena las features por dependencias y numera sus
                                archivos (features/01-<id>.md, 02-...) en orden de lectura
  approve [--skip-gh-check]     aprueba el plan (solo lo puede hacer una persona); en el equipo
                                de 4 comprueba gh si origin es GitHub; carriles no hace I/O remota
  publish <id>                  (re)publica una feature terminada: sube el commit y abre el PR
  sync                          detecta PRs mergeados, sincroniza y despacha la siguiente feature
  rebase <id>                   devuelve una feature trabada a 'pending'. En el equipo de 4
                                pone el worktree del coder sobre la base;
                                en carriles, el daemon prepara la carpeta al reasignar el slice
  set-status <id> <estado> [--force]
                                cambia el estado de una feature (manual);
                                --force permite saltos que el ciclo no permite
"""


def _out(msg=""):
    print(msg)


def _err(msg):
    print(msg, file=sys.stderr)


def _load(plan_dir):
    try:
        return planlib.load(plan_dir)
    except planlib.PlanError as e:
        _err(str(e))
        return None


def _decisions_line(plan, plan_dir):
    settled = planlib.settled_decisions(plan_dir)
    needed = planlib.min_decisions(plan)
    if settled is None:
        return f"Decisiones de la entrevista ({planlib.DECISIONS_FILE}): no existe (minimo {needed})"
    return f"Decisiones de la entrevista ({planlib.DECISIONS_FILE}): {len(settled)} cerradas (minimo {needed})"


def cmd_validate(plan_dir):
    plan = _load(plan_dir)
    if plan is None:
        return 1
    errors, warnings = planlib.validate(plan, plan_dir)
    for w in warnings:
        _out(f"WARNING: {w}")
    for e in errors:
        _err(f"ERROR: {e}")
    if errors:
        _err(f"PLAN INVALID: {len(errors)} error(s), {len(warnings)} warning(s).")
        return 2
    _out(f"PLAN OK: {len(plan['features'])} feature(s), {len(warnings)} warning(s).")
    return 0


def cmd_show(plan_dir):
    plan = _load(plan_dir)
    if plan is None:
        return 1
    _out(f"Plan: {plan.get('title', '')} ({plan.get('status', '?')})")
    _out(_decisions_line(plan, plan_dir))
    features = plan.get("features", [])
    for i, f in enumerate(features, 1):
        _out("")
        _out(f"{planlib.feature_prefix(i, len(features))}. [{f.get('status', '?')}] "
             f"{f.get('id', '?')} - {f.get('title', '')}")
        _out(f"  Resumen: {f.get('summary', '')}")
        _out(f"  Depende de: {', '.join(f.get('depends_on', [])) or '-'}")
        if f.get("lane") is not None:
            _out(f"  Carril: {f['lane']}")
        _out(f"  Lineas estimadas: {f.get('est_lines', '?')}")
        for a in f.get("acceptance", []):
            _out(f"  - {a}")
    return 0


def cmd_status(plan_dir):
    plan = _load(plan_dir)
    if plan is None:
        return 1
    _out(f"Plan: {plan.get('title', '')} - estado: {plan.get('status', '?')}")
    if plan.get("base_branch"):
        _out(f"Rama base: {plan['base_branch']}")
    if plan.get("target_branch"):
        _out(f"Rama destino: {plan['target_branch']}")
    if plan.get("depends_on_plan"):
        _out(f"Depende del plan: {plan['depends_on_plan']}")
    _out(_decisions_line(plan, plan_dir))
    features = planlib._features(plan)
    if planlib.is_lanes_plan(plan_dir, plan):
        for i, f in enumerate(features, 1):
            _status_feature(f, i, len(features))
        ready = plan_lanes.ready_features(plan)
        _out("Proximos slices listos: " + (", ".join(f["id"] for f in ready) or "ninguno"))
        return 0
    if not planlib.has_groups(plan):
        for i, f in enumerate(features, 1):
            _status_feature(f, i, len(features))
        nxt = planlib.next_ready_feature(plan)
        _out(f"Proxima feature lista: {nxt['id'] if nxt else 'ninguna'}")
        return 0
    units = planlib.group_units(plan)
    position, upcoming = 0, None
    for number, unit in enumerate(units, 1):
        name = planlib.group_of(unit[0]) or unit[0].get("id", "?")
        merged = sum(f.get("status") == "merged" for f in unit)
        _out(f"Grupo {number} de {len(units)}: {name} ({merged} de {len(unit)} mergeadas)")
        for f in unit:
            position += 1
            _status_feature(f, position, len(features))
        if upcoming is None and all(f.get("status") == "pending" for f in unit):
            upcoming = f"{name} ({', '.join(f.get('id', '?') for f in unit)})"
    _out(f"Proximo grupo: {upcoming or 'ninguno'}")
    return 0


def _status_feature(f, position, total):
    _out(f"  {planlib.feature_prefix(position, total)}. {f.get('status', '?'):<15} {f.get('id', '?')}")
    if f.get("lane") is not None:
        _out(f"      carril: {f['lane']}")
    if f.get("base_commit"):
        _out(f"      commit base: {f['base_commit'][:10]}")
    if f.get("final_commit"):
        _out(f"      commit final: {f['final_commit'][:10]}")
    if f.get("pr_url"):
        _out(f"      PR: {f['pr_url']}")
    if f.get("worktree"):
        _out(f"      worktree: .worktrees/{f['worktree']}")
    if isinstance(f.get("defects"), dict) and f["defects"]:
        _out("      defectos: " + ", ".join(f"{k}={v}" for k, v in sorted(f["defects"].items())))
    metrics = f.get("metrics") if isinstance(f.get("metrics"), dict) else None
    if metrics and "prod_lines" in metrics:
        outside = metrics.get("outside_allowed") or []
        _out(f"      lineas de produccion: ~{metrics['prod_lines']} (guia ~{planlib.LINE_GUIDE})"
             f"; fuera de allowed_paths: {len(outside)}"
             f"; rondas de review: {f.get('review_rounds', 0)}"
             f"{'; escalada al architect' if f.get('escalated') else ''}")


def cmd_renumber(plan_dir):
    if _load(plan_dir) is None:
        return 1
    try:
        moved = planlib.renumber(plan_dir)
    except planlib.PlanError as e:
        _err(f"No se pudo ordenar el plan: {e}")
        return 2
    for old, new in moved:
        _out(f"  {old} -> {new}")
    _out(f"Plan ordenado: {len(moved)} archivo(s) renombrado(s); orden de lectura actualizado en general.md.")
    if moved:
        _out("Si el plan ya estaba aprobado, hay que aprobarlo de nuevo: swarm-kura plan approve")
    return 0


GITHUB_URL_RE = re.compile(
    r"^(?:https?://(?:[^@/]+@)?github\.com/|git://github\.com/|git@github\.com:|"
    r"ssh://git@(?:ssh\.)?github\.com(?::\d+)?/)([^/]+/[^/]+?)(?:\.git)?/?$")
NETWORK_ERROR_RE = re.compile(
    r"could not resolve|dial tcp|error connecting|network is unreachable|no route to host|"
    r"connection (refused|reset|timed out)|i/o timeout|tls handshake timeout|check your internet",
    re.IGNORECASE)


def _gh_problem(plan_dir, flow=None):
    """(blocking reason and fix, warning) about opening PRs on GitHub."""
    root = planlib.project_root(plan_dir)
    match = GITHUB_URL_RE.match(planlib.git_origin_url(root))
    if not match:
        return "", ""
    repo = match.group(1)
    run = flow.gh if flow is not None else plan_flow.run_gh
    r = run(["repo", "view", repo, "--json", "viewerPermission"], cwd=root, timeout=20)
    detail = r.err or r.out
    if r.rc == 127:
        return "gh (GitHub CLI) no esta instalado. Instalalo (https://cli.github.com) y corre `gh auth login`.", ""
    if r.rc == 124 or (r.rc != 0 and NETWORK_ERROR_RE.search(detail)):
        return "", f"no se pudo comprobar el acceso a GitHub ({detail}); se sigue sin comprobarlo."
    if r.rc != 0:
        return (f"gh no puede acceder a {repo}: {detail}\n"
                "Corre `gh auth login` con una cuenta que tenga permiso de escritura en ese repositorio."), ""
    try:
        permission = json.loads(r.out).get("viewerPermission")
    except (ValueError, AttributeError):
        permission = None
    if permission not in ("ADMIN", "MAINTAIN", "WRITE"):
        return (f"la cuenta de gh no puede subir ramas a {repo} (permiso: {permission or 'desconocido'}). "
                "Pedi permiso de escritura o cambia de cuenta con `gh auth login`."), ""
    return "", ""


def cmd_approve(plan_dir, env, skip_gh_check=False, flow=None):
    if env.get("SWARMFORGE_ROLE"):
        _err(
            "Solo una persona puede aprobar el plan: este comando no se puede "
            "ejecutar desde dentro de un agente (SWARMFORGE_ROLE esta definida). "
            "Ejecuta `swarm-kura plan approve` desde tu propia terminal."
        )
        return 3
    plan = _load(plan_dir)
    if plan is None:
        return 1
    errors, warnings = planlib.validate(plan, plan_dir)
    for w in warnings:
        _out(f"Advertencia: {w}")
    if errors:
        _err("No se puede aprobar: el plan tiene errores.")
        for e in errors:
            _err(f"  - {e}")
        return 2
    if not skip_gh_check and not planlib.is_lanes_plan(plan_dir, plan):
        problem, warning = _gh_problem(plan_dir, flow)
        if warning:
            _out(f"Advertencia: {warning}")
        if problem:
            _err(f"No se aprobo el plan: {problem}\n"
                 "Para aprobar sin esta comprobacion: swarm-kura plan approve --skip-gh-check")
            return 1
    try:
        planlib.approve(plan_dir, now_iso())
    except planlib.PlanError as e:
        _err(f"No se pudo aprobar el plan: {e}")
        return 1
    if planlib.is_lanes_plan(plan_dir, plan):
        _out("Plan aprobado. El daemon creara la rama general y despachara los slices listos.")
    else:
        _out("Plan aprobado. El especificador ya puede entregar la primera feature al coder.")
    return 0


def cmd_set_status(plan_dir, feature_id, status, env, force=False):
    if env.get("SWARMFORGE_ROLE"):
        _err(
            "Solo una persona puede cambiar el estado de una feature: este comando "
            "no se puede ejecutar desde dentro de un agente."
        )
        return 3
    # Statuses move automatically with the handoffs and merge detection; this
    # manual edge stays for repairs (awaiting_merge -> merged when detection
    # cannot see the merge), plus --force. Checked against TRANSITIONS.
    try:
        planlib.set_feature_status(plan_dir, feature_id, status, force=force)
    except planlib.TransitionError as e:
        _err(
            f"Cambio de estado no permitido para '{e.feature_id}': {e.current} -> {e.target} "
            f"({e.reason}). Si estas seguro, repite el comando con --force."
        )
        return 1
    except planlib.PlanError as e:
        _err(str(e))
        return 1
    _out(f"Feature {feature_id}: estado cambiado a {status}.")
    return 0


def _human_only(env, what):
    if env.get("SWARMFORGE_ROLE"):
        _err(
            f"Solo una persona puede {what}: este comando no se puede ejecutar "
            "desde dentro de un agente."
        )
        return False
    return True


def _flow(plan_dir, flow=None):
    if flow is not None:
        return flow
    return plan_flow.PlanFlow(planlib._project_root(plan_dir))


def cmd_publish(plan_dir, feature_id, env, flow=None):
    if not _human_only(env, "publicar una feature"):
        return 3
    flow = _flow(plan_dir, flow)
    result = flow.publish(feature_id)
    if not result.ok:
        _err(f"No se pudo publicar '{feature_id}': {result.message}")
        return 1
    _out(f"Feature {feature_id} publicada: {result.pr_url}")
    return 0


def cmd_sync(plan_dir, env, flow=None):
    if not _human_only(env, "sincronizar el plan"):
        return 3
    if not planlib.exists(plan_dir):
        _err(f"No hay plan en {planlib.plan_path(plan_dir)}.")
        return 1
    flow = _flow(plan_dir, flow)
    roles = plan_flow.roles_from_tsv(flow.root / ".swarmforge" / "roles.tsv")
    actions = flow.poll_merges(roles, force=True)
    if not actions:
        _out("Nada que sincronizar (ningun PR mergeado nuevo o la sincronizacion quedo pendiente; ver .swarmforge/logs/plan-flow.log).")
        return 0
    for action in actions:
        _out(f"- {action}")
    return 0


def cmd_rebase(plan_dir, feature_id, env, flow=None):
    """Put a stuck feature back on the base and reopen it."""
    if not _human_only(env, "reabrir una feature"):
        return 3
    if not planlib.exists(plan_dir):
        _err(f"No hay plan en {planlib.plan_path(plan_dir)}.")
        return 1
    flow = _flow(plan_dir, flow)
    ok, message = flow.rebase_feature(feature_id)
    if not ok:
        _err(f"No se pudo reabrir '{feature_id}': {message}")
        return 1
    _out(message)
    return 0


def main(argv, plan_dir=None, env=None, flow=None):
    env = os.environ if env is None else env
    if not argv or argv[0] in ("-h", "--help", "help"):
        _out(USAGE)
        return 0 if argv else 1
    plan_dir = plan_dir or planlib.locate_plan_dir()
    cmd, rest = argv[0], argv[1:]
    if cmd == "validate" and not rest:
        return cmd_validate(plan_dir)
    if cmd == "show" and not rest:
        return cmd_show(plan_dir)
    if cmd == "status" and not rest:
        return cmd_status(plan_dir)
    if cmd == "renumber" and not rest:
        return cmd_renumber(plan_dir)
    if cmd == "approve" and rest in ([], ["--skip-gh-check"]):
        return cmd_approve(plan_dir, env, bool(rest), flow)
    if cmd == "publish" and len(rest) == 1:
        return cmd_publish(plan_dir, rest[0], env, flow)
    if cmd == "sync" and not rest:
        return cmd_sync(plan_dir, env, flow)
    if cmd == "rebase" and len(rest) == 1:
        return cmd_rebase(plan_dir, rest[0], env, flow)
    if cmd == "set-status":
        force = "--force" in rest
        args = [a for a in rest if a != "--force"]
        if len(args) == 2:
            return cmd_set_status(plan_dir, args[0], args[1], env, force=force)
    _err(USAGE)
    return 1
