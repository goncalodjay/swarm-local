#!/usr/bin/env bash
#
# Prueba la TUI de swarm-kura con Bombadil, sin agentes ni herdr reales.
#
# Crea un proyecto de juguete en una carpeta temporal, con un `herdr` y un
# `swarm` falsos, y suelta ahí la TUI.
#
#   tests/bombadil/run.sh                 # TUI instalada, 1 minuto
#   TIME=5m tests/bombadil/run.sh         # más tiempo
#   TUI_BIN=$PWD/tui/dist/swarm-tui tests/bombadil/run.sh   # tu build local
#   BREAK=1 tests/bombadil/run.sh         # dato erróneo a propósito: debe fallar
#
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
KURA_HOME="${SWARM_KURA_HOME:-$HOME/.swarm-kura}"
TUI_BIN="${TUI_BIN:-$KURA_HOME/versions/$(cat "$KURA_HOME/current")/tui/dist/swarm-tui}"
TIME="${TIME:-1m}"
TRACE="${TRACE:-${TMPDIR:-/tmp}/swarm-tui.trace}"
[ -x "$TUI_BIN" ] || { echo "No encuentro la TUI: $TUI_BIN" >&2; exit 1; }

FIX="$(mktemp -d)"
trap 'rm -rf "$FIX"' EXIT
mkdir -p "$FIX/bin" "$FIX/.swarmforge"

echo "bombadil-fake" >"$FIX/.swarmforge/herdr-session"

n=1
for role in specifier coder reviewer architect; do
  mkdir -p "$FIX/wt/$role/.swarmforge/handoffs/inbox/in_process"
  printf '%s\t%s\t%s\t%s\t%s\tclaude\ttask\tp%s\tw%s\n' \
    "$role" "$role" "$FIX/wt/$role" "fake-$role" "$role" "$n" "$n" >>"$FIX/.swarmforge/roles.tsv"
  n=$((n + 1))
done

cat >"$FIX/.swarmforge/agents.json" <<'JSON'
{"specifier":{"status":"running"},"coder":{"status":"running"},
 "reviewer":{"status":"parked"},"architect":{"status":"failed"}}
JSON

task="login-form"
[ "${BREAK:-0}" = 1 ] && task="otra-tarea"
printf 'type: task\ntask: %s\ncreated_at: 2026-01-01T10:00:00Z\n\n' "$task" \
  >"$FIX/wt/coder/.swarmforge/handoffs/inbox/in_process/001.handoff"

cat >"$FIX/bin/herdr" <<'SH'
#!/bin/sh
case "$*" in
  *"agent list"*) echo '{"result":{"agents":[{"pane_id":"p1","agent_status":"idle"},{"pane_id":"p2","agent_status":"working"}]}}' ;;
  *"pane get"*) exit 1 ;;
esac
exit 0
SH
printf '#!/bin/sh\nexit 0\n' >"$FIX/swarm"
chmod +x "$FIX/bin/herdr" "$FIX/swarm"

unset LANGFUSE_PUBLIC_KEY LANGFUSE_SECRET_KEY LANGFUSE_BASE_URL HERDR_ENV
export PATH="$FIX/bin:$PATH" SWARMTUI_NOTIFY=0 SWARMTUI_SOUND=0

cd "$FIX"
status=0
bombadil terminal test \
  --specification="$HERE/spec.ts" \
  --time-limit="$TIME" \
  --quiescence-timeout-ms=50 \
  --exit-on-violation \
  --output-path="$TRACE" --output-path-overwrite \
  "$TUI_BIN" || status=$?

echo
echo "Resultado: $status (0 = sin fallos, 2 = regla violada, 1 = error)"
echo "Ver pantallas: bombadil trace '$TRACE' --screen --color"
exit "$status"
