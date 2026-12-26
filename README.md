# Swarm local (swarm-kura)

Plantilla local y autónoma para correr SwarmForge en tus proyectos con agentes `claude`, `codex`, `opencode`, `pi`, `hermes`, `copilot`, `grok` o `kiro-cli`. Se distribuye como el CLI **`swarm-kura`**: se instala con un solo comando (sin clonar este repo), se actualiza con `swarm-kura update` y permite cambiar agentes y modelos con `swarm-kura change`. Una vez instalado, el swarm no descarga nada al arrancar.

## Índice

- [Instalación rápida](#instalación-rápida)
- [Cómo funciona la distribución](#cómo-funciona-la-distribución)
- [Instalación por sistema operativo](#instalación-por-sistema-operativo): [macOS](#macos) · [Linux](#linux) · [Windows](#windows)
- [Opciones del instalador](#opciones-del-instalador)
- [Primeros pasos en un proyecto](#primeros-pasos-en-un-proyecto)
- [Comandos](#comandos): [`swarm-kura`](#swarm-kura) · [`./swarm`](#swarm-dentro-del-proyecto) · [TUI](#atajos-de-la-tui) · [`plan`](#plan-de-features)
- [Cambiar agentes o modelos](#cambiar-agentes-o-modelos-swarm-kura-change)
- [Actualizar](#actualizar) · [Desinstalar](#desinstalar)
- [Requisitos](#requisitos)

## Instalación rápida

| Sistema | Comando |
| --- | --- |
| macOS / Linux | `curl -fsSL https://raw.githubusercontent.com/goncalodjay/swarm-local/master/install.sh \| bash` |
| Windows (PowerShell) | `irm https://raw.githubusercontent.com/goncalodjay/swarm-local/master/install.ps1 \| iex` |
| Windows (Git Bash) | igual que macOS / Linux |

Abrí una terminal nueva para que tome el `PATH` y comprobá:

```sh
swarm-kura version
swarm-kura doctor
```

## Cómo funciona la distribución

`swarm-kura` se publica como **GitHub Releases** de este repo, igual que Claude Code, opencode o Hermes. Cada release (`vX.Y.Z`, que coincide con el archivo `VERSION`) trae un bundle por plataforma:

| Asset | Contenido |
| --- | --- |
| `swarm-kura-<os>-<arch>.tar.gz` (+ `.sha256`) | El CLI, `swarm-init`, la plantilla, la **TUI precompilada** y el **toolchain Gherkin** de esa plataforma. |
| `swarm-tui-<os>-<arch>.bin` (+ `.sha256`) | Solo el binario de la TUI (lo usan las instalaciones desde rama o desde un clon). |
| `manifest.json`, `VERSION` | Índice de la release con los sha256. |

Plataformas publicadas: `darwin-arm64` (Apple Silicon), `darwin-x64` (Intel), `linux-x64`, `linux-arm64` y `windows-x64`.

Qué hace el instalador, paso a paso:

1. **Detecta el sistema y la arquitectura.** Bajo Rosetta instala la build nativa arm64.
2. **Revisa las dependencias** (bash ≥ 4, Python ≥ 3.10, git, tar, herdr y engram) y ofrece instalar las que faltan con el gestor del sistema. Siempre pregunta antes.
3. **Descarga el bundle** de la última release para tu plataforma, **verifica el sha256** y lo descomprime en `~/.swarm-kura/versions/<versión>`. No compila nada.
4. **Activa esa versión.** Escribe `~/.swarm-kura/current`, crea el lanzador `~/.local/bin/swarm-kura` y agrega `~/.local/bin` al `PATH` de tu shell. Se conservan las últimas 3 versiones.

```text
~/.swarm-kura/
├── current              # versión activa (archivo de texto; funciona igual en Windows)
├── config               # repo y, si la elegiste, rama de desarrollo
└── versions/
    ├── v0.2.0/
    └── v0.3.0/
~/.local/bin/swarm-kura  # lanzador (más swarm-kura.cmd en Windows)
```

Si se instala desde una rama (`--branch`) o todavía no hay ninguna release, el instalador baja el código de esa rama. La TUI la toma de la última release; si no hay ninguna, la compila una vez con Bun, que instala solo si hace falta.

Para publicar una versión nueva (mantenedores): actualizá `VERSION`, hacé commit y pusheá el tag `vX.Y.Z`. El workflow `release.yml` compila la TUI y el toolchain para las 5 plataformas y publica la release. Ver [docs/distribution.md](docs/distribution.md).

## Instalación por sistema operativo

### macOS

```sh
curl -fsSL https://raw.githubusercontent.com/goncalodjay/swarm-local/master/install.sh | bash
```

- Funciona con el `/bin/bash` 3.2 que trae macOS y con zsh. El instalador no exige nada previo más allá de `curl`.
- **Homebrew** es el gestor que usa para lo que falte. Si no lo tenés, el instalador lista qué falta y cómo instalarlo a mano; para instalar Homebrew: <https://brew.sh>.
- macOS trae **bash 3.2** y **Python 3.9**, y el swarm necesita bash ≥ 4 y Python ≥ 3.10. El instalador ofrece `brew install bash` y `brew install python@3.12`; no hace falta cambiar tu shell por defecto. `swarm-init` se re-ejecuta solo con el bash nuevo, y los scripts buscan `python3.12`, `python3.13`, etc. y las rutas de Homebrew antes que `/usr/bin/python3`.
- Instala `herdr` con `brew install herdr` y `engram` con `brew install gentleman-programming/tap/engram`.
- Detecta Apple Silicon o Intel. En una terminal bajo Rosetta igual instala la build arm64 nativa.
- El `PATH` se agrega a `~/.zshrc` (zsh, el shell por defecto) o a `~/.bash_profile` (bash).
- Durante el swarm se usa `caffeinate` para que la Mac no se suspenda.

### Linux

```sh
curl -fsSL https://raw.githubusercontent.com/goncalodjay/swarm-local/master/install.sh | bash
```

- Detecta el gestor de paquetes: `apt-get` (Debian/Ubuntu), `dnf`/`yum` (Fedora/RHEL), `pacman` (Arch), `zypper` (openSUSE) o `apk` (Alpine). Usa `sudo` solo para instalar paquetes, después de preguntarte.
- Si tu distro trae Python < 3.10, instalá uno más nuevo con `pyenv`, `mise` o `uv`. Los scripts lo encuentran solos, o podés forzarlo con `SWARMFORGE_PYTHON=/ruta/python3.12`.
- `herdr` se instala con `curl -fsSL https://herdr.dev/install.sh | sh`. `engram` sale de Homebrew si tenés Linuxbrew; si no, el instalador baja el binario de la [última release de engram](https://github.com/Gentleman-Programming/engram/releases), verifica su `checksums.txt` y lo deja en `~/.local/bin`.
- Soporta `x86_64` y `aarch64` (Raspberry Pi 64-bit, Graviton, etc.).
- El `PATH` se agrega a `~/.bashrc`, `~/.zshrc` o `~/.config/fish/conf.d/swarm-kura.fish`, según tu shell.
- WSL funciona igual que Linux.
- Mientras corre el swarm, `systemd-inhibit --what=sleep:idle` evita que el equipo se suspenda (en Hyprland, `hypridle` respeta esos bloqueos salvo que tengas `ignore_systemd_inhibit = true`).
- Los avisos de escritorio usan `notify-send`: instalá `libnotify` y tené un demonio de notificaciones corriendo (`mako`, `dunst` o `swaync` en Hyprland). Sin eso el swarm funciona igual, sin avisos.
- `swarm-kura doctor` revisa las dos cosas.

### Pasar tus proyectos de otra máquina (por ejemplo, de macOS a Linux)

1. En la máquina vieja, terminá o pausá el trabajo en curso y frená el swarm: `swarm-kura stop`.
2. Copiá cada proyecto **con** `.swarmforge/` y `.worktrees/` (por ejemplo `rsync -a proyecto/ nueva:~/dev/proyecto/`). Un `git clone` solo trae lo commiteado: perdés las ramas `swarmforge-*` sin pushear y el estado del swarm.
3. En la máquina nueva, instalá `swarm-kura` (arriba) y los CLIs de los agentes que usás, e iniciá sesión en cada uno (`claude`, `codex login`, `kiro-cli login`, `opencode auth login`...).
4. En cada proyecto, corré `swarm-kura update --force`. Reinstala la TUI y el toolchain Gherkin compilados para este sistema; los de la otra máquina no funcionan acá. `swarm-kura doctor` te avisa si quedó alguno de otra plataforma, y `./swarm` se niega a abrir una TUI de otro sistema.
5. Arrancá con `swarm-kura run`. Al iniciar, el swarm reengancha los worktrees a la ruta nueva (por ejemplo de `/Users/vos/...` a `/home/vos/...`) sin perder sus ramas ni commits. Si dejaste una copia del proyecto en la misma máquina, el original conserva los suyos.

Qué no viaja:

- Las conversaciones de los agentes: cada CLI las guarda en tu home y por ruta. El primer `--resume` falla y el swarm relanza ese rol con una sesión nueva; el trabajo y el plan siguen en el proyecto.
- Las aprobaciones de plan (`~/.swarmforge/approvals`) van atadas a la ruta del proyecto: volvé a aprobar con `swarm-kura plan approve`.
- Las skills globales que instalaste fuera del swarm (`~/.agents/skills`, `~/.claude/skills`, `~/.kiro/skills`): copialas o reinstalalas. Las del banco del swarm viajan con el proyecto.

### Windows

```powershell
irm https://raw.githubusercontent.com/goncalodjay/swarm-local/master/install.ps1 | iex
```

- El swarm corre sus scripts con **Git Bash**. `install.ps1` busca Git for Windows y, si no está, ofrece instalarlo con `winget install Git.Git`. Después descarga `install.sh` y lo ejecuta con Git Bash.
- Las dependencias que faltan se ofrecen con `winget`: Python 3.12 (`Python.Python.3.12`) y Git. `herdr` se instala con su script de PowerShell. Para `engram`, el instalador te pasa el enlace a su guía.
- Agrega `%USERPROFILE%\.local\bin` al `PATH` del usuario. Ahí quedan `swarm-kura` (para Git Bash) y `swarm-kura.cmd` (para PowerShell y cmd). Abrí una terminal nueva después de instalar.
- No hace falta WSL: `herdr` corre nativo en Windows. Igual podés instalarlo dentro de WSL con el comando de Linux.
- Para pasar opciones desde PowerShell:

  ```powershell
  & ([scriptblock]::Create((irm https://raw.githubusercontent.com/goncalodjay/swarm-local/master/install.ps1))) --yes
  ```

- Desde Git Bash también podés usar el one-liner de macOS/Linux.

## Opciones del instalador

En macOS/Linux/Git Bash, pasá las opciones a `install.sh` con `bash -s --`:

```sh
curl -fsSL https://raw.githubusercontent.com/goncalodjay/swarm-local/master/install.sh | bash -s -- --yes
curl -fsSL https://raw.githubusercontent.com/goncalodjay/swarm-local/master/install.sh | bash -s -- --version v0.3.0
```

| Opción | Qué hace |
| --- | --- |
| `--version vX.Y.Z` | Instala una release concreta en vez de la última. |
| `--branch <rama>` | Instala desde una rama (canal de desarrollo). `swarm-kura update` la recuerda. |
| `--yes` | Instala las dependencias faltantes sin preguntar. |
| `--no-deps` | No revisa ni instala dependencias. |
| `--no-modify-path` | No toca tu `.zshrc`/`.bashrc`/`PATH`. |
| `--force` | Reinstala aunque esa versión ya esté instalada. |
| `--from <dir>` | Instala desde un checkout local (desarrollo). |

| Variable | Para qué |
| --- | --- |
| `SWARM_KURA_REPO` | Instalar desde un fork (`usuario/repo`). |
| `SWARM_KURA_HOME` | Carpeta de instalación (por defecto `~/.swarm-kura`). |
| `SWARM_KURA_BIN_DIR` | Dónde va el lanzador (por defecto `~/.local/bin`). |
| `GITHUB_TOKEN` | Evita el límite de la API de GitHub en CI o redes compartidas. |
| `SWARMFORGE_PYTHON` | Python a usar si tenés varios. |

## Primeros pasos en un proyecto

```sh
cd /ruta/a/tu/proyecto        # idealmente un repo git
swarm-kura init               # wizard: lenguajes, equipo (4 o 2 agentes), auto-aprobación y, por rol, agente/modelo/thinking
swarm-kura run                # levanta el swarm y abre la TUI (equivale a ./swarm)
```

`swarm-kura init` copia `swarm`, `swarm.cmd` y `swarmforge/` al proyecto. Además:

- sustituye los lenguajes en la constitución;
- genera `swarmforge/swarmforge.conf` con una fila por rol: `specifier`, `coder`, `reviewer` y `architect`, o solo `specifier` y `reviewer` si elegís el [equipo de 2 agentes](#equipo-de-2-agentes);
- instala el toolchain Gherkin de tu plataforma en `.swarmforge/toolchain`;
- protege el repo para que nada del swarm se publique (ver [Nada del swarm en los commits](#nada-del-swarm-en-los-commits)).

No pisa una instalación existente: para eso están `update` y `change`. Los lenguajes y el equipo se pueden pasar de antemano con `swarm-kura init -l "TypeScript, SQL" --team 2`.

Mientras el `specifier` arranca, la TUI muestra "Starting swarm". Corre un agente a la vez: los demás roles se lanzan cuando les llega trabajo y se estacionan (`parked`) al quedar libres. Al volver a correr el swarm, cada rol retoma la sesión de su feature en curso (`.swarmforge/agents.json`).

## Comandos

### `swarm-kura`

Los comandos de proyecto buscan `swarmforge/swarmforge.conf` en el directorio actual o en sus padres, así que funcionan desde cualquier subcarpeta del proyecto.

| Comando | Qué hace |
| --- | --- |
| `swarm-kura init [dir] [-l "Go, SQL"] [--team 4\|2] [--claude-config DIR]` | Instala el swarm en el proyecto (por defecto el directorio actual) con el wizard de lenguajes, agentes, modelos y thinking. Alias: `install`. |
| `swarm-kura run [dir]` | Levanta el swarm y abre la TUI (`./swarm`). Alias: `start`. |
| `swarm-kura stop [dir]` | Detiene todos los agentes, el daemon de handoffs y la sesión de herdr (`./swarm stop`). |
| `swarm-kura tui [dir]` | Reabre la TUI sobre un swarm que ya está corriendo (`./swarm tui`). |
| `swarm-kura plan <subcomando>` | Pasa a `swarm-kura plan ...` (ver [Plan de features](#plan-de-features)). |
| `swarm-kura change [rol...] [opciones]` | Cambia agente, modelo o thinking de uno o más roles sin repetir la instalación. Alias: `config`. Ver [la sección propia](#cambiar-agentes-o-modelos-swarm-kura-change). |
| `swarm-kura update [dir] [opciones]` | Actualiza swarm-kura a la última release y, si estás dentro de un proyecto, también el proyecto. Alias: `upgrade`. Con `--claude-config DIR` fija además la [cuenta de Claude del proyecto](#cuenta-de-claude-por-proyecto). Ver [Actualizar](#actualizar). |
| `swarm-kura doctor [dir]` | Diagnóstico: bash ≥ 4, Python ≥ 3.10, git, herdr, engram, curl, los CLIs de agentes instalados y, dentro de un proyecto, la versión instalada, los agentes configurados, la TUI y el toolchain. |
| `swarm-kura version` | Versión instalada, canal (`release`, `branch` o `local`) y ruta. |
| `swarm-kura uninstall` | Borra `~/.swarm-kura` y el lanzador. No toca los proyectos. |
| `swarm-kura help` | Ayuda resumida. |

Opciones de `update`:

| Opción | Qué hace |
| --- | --- |
| `--check` | Solo informa si hay una versión nueva. |
| `--no-project` | Actualiza solo el CLI, no el proyecto actual. |
| `--force` | Reinstala aunque ya esté al día, y actualiza el proyecto igual. |
| `--version vX.Y.Z` | Va a una versión concreta (también sirve para volver atrás). |
| `--branch <rama>` | Cambia al canal de una rama. |
| `--deps` | Revisa e instala dependencias durante la actualización. |
| `-y`, `--yes` | Sin confirmaciones. Necesario en CI o sin terminal. |

### `./swarm` (dentro del proyecto)

`swarm-kura run/stop/tui/plan` son atajos de este script, que queda en la raíz de cada proyecto. En Windows también está `swarm.cmd`.

| Comando | Qué hace |
| --- | --- |
| `./swarm` | Levanta el swarm y abre la TUI. |
| `./swarm --no-tui` | Levanta el swarm sin abrir la TUI. |
| `./swarm tui` | Reabre la TUI. |
| `./swarm stop` | Detiene todo sin abrir la TUI. |
| `swarm-kura plan ...` | Gestión del plan de features. |

### Atajos de la TUI

| Tecla | Qué hace |
| --- | --- |
| `↑` / `↓` (o `j` / `k`) | Elegir un rol. |
| `Tab` | Pasar el foco entre la lista de roles y el menú. |
| `Enter` | Entra a la terminal de ese agente (herdr). Si el rol está estacionado, primero lo despierta (retoma su sesión) y entra cuando arrancó; un segundo `Enter` entra a su shell sin esperar. Al salir de herdr volvés a la TUI. |
| `h` | Historial completo del rol elegido: su última respuesta y todos los mensajes que mandó o recibió, con el resumen de cambios. `↑`/`↓` para desplazarse, `h` o `Esc` para cerrar. |
| `q` o `Ctrl+k q` | Cierra la TUI **y detiene todo** (agentes, daemon y la sesión de herdr) para liberar memoria. Cerrar la ventana de la terminal hace lo mismo. |

### Plan de features

Resumen; el detalle está en [Plan de features](#plan-de-features-1).

| Comando | Qué hace |
| --- | --- |
| `swarm-kura plan status` | Estado de cada feature (por grupo, si el plan los usa), su PR y qué sigue. |
| `swarm-kura plan show` · `validate` | Muestra · valida el plan. |
| `swarm-kura plan approve` | Aprueba el plan. Solo una persona puede hacerlo: el comando se niega a correr dentro de un agente. |
| `swarm-kura plan start <id>` | Equipo de 2 agentes: el specifier inicia el grupo de esa feature sobre la base (los siguientes arrancan solos tras mergear el actual). |
| `swarm-kura plan publish <id>` · `sync` · `rebase <id>` | Publica el PR de una feature · fuerza la detección de merges · devuelve una feature trabada a `pending`. |
| `swarm-kura plan set-status <id> <estado> [--force]` | Cambia el estado de una feature a mano. |

## Cambiar agentes o modelos: `swarm-kura change`

**Interactivo** (`swarm-kura change`):

1. Muestra la tabla de roles y elegís uno o varios (`2`, `1,3`, `a` = todos).
2. Para cada rol elegís si cambiás **solo el modelo**, **el agente (y su modelo)** o **solo el thinking**.
3. Los modelos salen del mismo descubrimiento en vivo que usa `swarm-init`. Si no responde, usa el catálogo estático, y la opción "Otro" acepta cualquier id.
4. Muestra el diff, pide confirmación y guarda. El archivo anterior queda como `swarmforge.conf.bak.<fecha>`.

**Sin preguntas**, para los casos típicos:

```sh
swarm-kura change --list                                                     # ver la configuración actual
swarm-kura change architect --model opencode-go/kimi-k3 -y                   # cambiar solo el modelo de un rol
swarm-kura change --from-agent claude --agent codex --model gpt-5.6-luna -y  # sin créditos en Claude: pasar a Codex
swarm-kura change coder reviewer --agent opencode --model opencode-go/kimi-k3
swarm-kura change --all --thinking high                                      # thinking de todos los roles
swarm-kura change coder --agent hermes --provider opencode-go --model minimax-m3
```

| Opción | Qué hace |
| --- | --- |
| `rol...` | Roles a cambiar (`specifier`, `coder`, `reviewer`, `architect`). |
| `--all` | Aplica a todos los roles. |
| `--from-agent <agente>` | Aplica a todos los roles que hoy usan ese agente. |
| `--agent <agente>` | Agente nuevo. Requiere `--model`. |
| `--model <modelo>` | Modelo nuevo (en `opencode` y `pi`, como `proveedor/modelo`). |
| `--provider <p>` | Proveedor del modelo (Hermes, o para separarlo del modelo). |
| `--thinking <nivel>` | `off`, `minimal`, `low`, `medium`, `high`, `xhigh` o `max`. Se traduce al flag de cada agente: `--effort`, `-c model_reasoning_effort=`, `--reasoning` o `--thinking`. |
| `--auto-approve` · `--no-auto-approve` | Activa o quita la auto-aprobación de permisos. |
| `-y` | Guarda sin pedir confirmación. |
| `-C <dir>` | Proyecto a modificar (por defecto, el actual). |

Al cambiar un rol se conservan su worktree, el modo `batch` y la auto-aprobación, que se traduce al flag del agente nuevo. Si el agente no cambia, también se conservan los argumentos extra que hayas agregado.

Un rol con agente o modelo distinto arranca una **sesión nueva** en su próximo lanzamiento, porque el scheduler no reanuda una sesión creada con otro backend. Si el swarm está corriendo, el cambio se aplica al reiniciarlo: `swarm-kura stop && swarm-kura run`.

## Actualizar

```sh
swarm-kura update            # CLI + el proyecto en el que estés parado
swarm-kura update --check    # ¿hay versión nueva?
```

`swarm-kura update` hace tres cosas:

1. Baja el instalador más reciente y, si hay una release nueva, la instala como en la instalación inicial (bundle + sha256, en `~/.swarm-kura/versions/`).
2. Si estás dentro de un proyecto y este quedó en una versión anterior (`.swarmforge/kura-version`), lo actualiza con la versión nueva (`swarm-init --update`).
3. Si algo sale mal, se puede volver a una versión anterior con `swarm-kura update --version vX.Y.Z`.

En cada proyecto:

- **Se reemplaza** lo que viene de la plantilla:
  - `swarmforge/scripts/`
  - los prompts de rol de la plantilla (`swarmforge/roles/*.prompt`)
  - `swarmforge/constitution.prompt` y `swarmforge/constitution/`
  - `swarm` y `swarm.cmd`
  - `.swarmforge/toolchain` y el binario de la TUI

  Las rutas del swarm pasan a `.git/info/exclude` (local, no se publica) y se quitan del `.gitignore` las líneas que versiones anteriores habían escrito; si cambió, el comando te avisa para que commitees ese `.gitignore`. Los lenguajes se leen de `project.prompt` o de `--languages`.
- **`swarmforge.conf` se reconcilia, no se pisa.** Se conservan tus filas de agente y modelo para los roles que siguen en la plantilla. El wizard pregunta solo por los roles nuevos, y se quitan los que la plantilla ya no tiene (por ejemplo `refactorer`). La versión anterior queda como `swarmforge/swarmforge.conf.bak`. Los prompts de rol propios que la plantilla no trae se conservan, con un aviso.
- **Antes de tocar nada** revisa tres cosas: si hay un swarm corriendo, si alguno de los archivos que va a sobrescribir tiene cambios sin commit y si hay worktrees sucios. Si no hay nada en riesgo, sigue sin preguntar. Si lo hay, lista exactamente qué, recomienda hacer commit y pide confirmación `(s/N)`:
  - `N` o Enter: cancela con código distinto de 0 y no modifica nada.
  - `s`: detiene el swarm, copia los archivos en riesgo a `.swarmforge/backup-<fecha-hora>/` y actualiza. Nunca se borra un worktree ni una rama con cambios sin commit. Para los roles obsoletos con worktree limpio ofrece eliminarlo; si no, imprime los comandos `git worktree remove` / `git branch -d`.
  - Sin terminal (CI, pipes) se cancela, salvo que pases `-y`. Si la plantilla agregó roles nuevos y no hay terminal para elegir su agente, también se cancela.
- **El estado vivo se conserva:** `.swarmforge/handoffs`, logs, notify, sesiones y `agents.json` de los roles vigentes. Así `./swarm` retoma las sesiones.

## Desinstalar

```sh
swarm-kura uninstall
```

Borra `~/.swarm-kura` y `~/.local/bin/swarm-kura` (y `swarm-kura.cmd`). Los proyectos no se tocan: cada uno tiene su propia copia de `swarm` y `swarmforge/`. La línea de `PATH` en tu `.zshrc`/`.bashrc` puede quedar; es inofensiva.

## Requisitos

El instalador revisa todo esto y ofrece instalar lo que falte.

| Herramienta | Versión mínima | macOS | Linux | Windows |
| --- | --- | --- | --- | --- |
| `bash` | 4.0 | `brew install bash` (el sistema trae 3.2) | ya viene | Git Bash (Git for Windows) |
| `python3` | 3.10 | `brew install python@3.12` (el sistema trae 3.9) | gestor de paquetes, o pyenv/mise/uv | `winget install Python.Python.3.12` |
| `git`, `curl`, `tar` | — | ya vienen (o `xcode-select --install`) | gestor de paquetes | Git for Windows |
| `herdr` | última estable | `brew install herdr` | `curl -fsSL https://herdr.dev/install.sh \| sh` | `irm https://herdr.dev/install.ps1 \| iex` |
| `engram` | última estable | `brew install gentleman-programming/tap/engram` | lo baja el instalador desde la [release de engram](https://github.com/Gentleman-Programming/engram/releases) (con checksum) | [guía de Engram](https://github.com/Gentleman-Programming/engram/blob/main/docs/INSTALLATION.md) |
| CLIs de agentes | — | solo los que uses: `claude`, `codex`, `opencode`, `pi`, `hermes`, `copilot`, `grok`, `kiro-cli` | | |

Bun y Node solo hacen falta para compilar la TUI cuando no hay binario publicado, y de eso se encarga el instalador. El binario de la TUI no necesita ningún runtime.

## Desde un clon (desarrollo)

```sh
git clone https://github.com/goncalodjay/swarm-local && cd swarm-local
./install.sh --from .                 # instala tu checkout como swarm-kura (canal "local")
bin/swarm-kura init /ruta/al/proyecto # o usar el CLI directo desde el clon
./install_swarm.sh /ruta/al/proyecto  # instalador clásico: instala o actualiza (swarm-init --update)
```

Desde un clon, `bin/swarm-kura update` solo actualiza el proyecto con el código del clon; para traer cambios, `git pull`.

## Detalles de ejecución

`./swarm` requiere `python3` (3.10+), `herdr`, `git` y el ejecutable configurado para cada rol (`pi`, `opencode`, `claude`, `codex`, `copilot`, `grok`, `hermes` o `kiro-cli`). La plantilla incluye localmente `gherkin-parser`, `gherkin-ir-dry-checker` y `gherkin-mutator` (build por plataforma, ver [Herramientas Gherkin por plataforma](#herramientas-gherkin-por-plataforma)); `swarm-init` instala el que corresponde al equipo bajo `.swarmforge/toolchain/bin` y los añade al `PATH` de cada agente. Las herramientas de mutación, CRAP y DRY específicas de cada lenguaje siguen siendo una decisión del proyecto: los agentes no las descargarán y pedirán indicaciones si una tarea las requiere.

`swarm-init` ya no necesita `node` en el destino: copia la TUI con `install -m 0755`. Para compilarla por primera vez o para una plataforma nueva, hace falta `node` + `bun` en la máquina de build (ver tabla de requisitos). El binario del TUI no requiere ningún runtime en la máquina destino.

## TUI

El dashboard (se abre con `./swarm`; `./swarm tui` lo reabre) está construido sobre [OpenTUI](https://github.com/anomalyco/opentui) y se distribuye como **binario autocontenido**: el usuario final no necesita Node ni Bun para ejecutarlo.

```sh
cd tui
npm install
npm run build   # produce tui/dist/swarm-tui para la plataforma actual
npm test
```

- **Bun solo hace falta para compilar y testear**, y viene como devDependency del propio proyecto (`npm install` lo trae). No hay que instalarlo en el sistema.
- El binario se compila **para la plataforma donde corrés el build**, que es la misma donde `swarm-init` lo instala. Si movés el repo a otro sistema operativo, recompilá.
- `tui/build.ts` existe porque OpenTUI carga su core nativo desde un paquete por plataforma. npm solo instala el que corresponde a la máquina, pero el bundler recorre las demás ramas igual; el script las stubea para que el build no dependa de instalar paquetes de otras plataformas.
- Los colores viven en un único archivo, `tui/src/theme.ts`: una paleta cruda, tokens semánticos y el tema que la UI consume. Para cambiar el color principal (violeta claro) editá `PALETTE.violet300` y nada más. `NO_COLOR` selecciona automáticamente el tema monocromo.
- Al presionar Enter sobre un rol, la TUI le entrega la terminal a `herdr` (`herdr --session <sesión>`) para adjuntarte a ese workspace; al salir, la TUI recupera la terminal. `tui/dev-preview.sh` simula los cuatro workspaces con `herdr` sin gastar agentes reales.

## Herdr y Windows

`./swarm` usa [Herdr](https://herdr.dev) (binario Rust, un solo archivo) en vez de tmux para levantar y direccionar la terminal de cada rol. Como Herdr corre nativamente en Windows, macOS y Linux, `./swarm` funciona en Windows sin WSL — antes tmux lo bloqueaba ahí. Cada corrida del swarm usa una sesión con nombre de Herdr (`swarmforge-<hash del path>`, ver `.swarmforge/herdr-session`), aislada de cualquier otra sesión de Herdr en la misma máquina; `swarm-cleanup.sh` cierra los cuatro workspaces cuando el rol `specifier` termina.

### Demonio resistente y UTF-8

- El demonio de handoffs (`handoffd`) no muere por un error puntual: cada ciclo (entrega, plan y scheduler) está protegido, el error se registra con traceback en `.swarmforge/daemon/handoffd.log` y el bucle sigue. Un error idéntico y persistente se registra una vez y luego solo cada 60 repeticiones con un contador, para no inundar el log.
- Todo `subprocess` en modo texto decodifica en UTF-8 con `errors="replace"` (en Windows el códec por defecto, cp1252, rompía con bytes que `herdr` imprime). El demonio y los paneles de los agentes arrancan con `PYTHONUTF8=1` y `PYTHONIOENCODING=utf-8`.

### Parking verificado y reintentos de wake-up

- Al aparcar un agente ocioso, el scheduler envía la interrupción y **verifica** que el proceso en primer plano del panel volvió a ser el shell; solo entonces marca el rol como `parked`. En Windows se envía `Ctrl+C`, una pausa de ~1 s y otro `Ctrl+C`. Si el agente ignora la interrupción, el rol sigue `running` y se registra `park-pending`/`park-failed` en `handoffd.log`.
- Nunca se escribe el launcher (`.swarmforge/prompts/<rol>.sh`) en un panel donde el agente sigue vivo (evita una segunda sesión vacía): primero se vuelve a detener y verificar; si no se consigue, el lanzamiento se difiere (`launch-deferred`) y se reintenta en el siguiente ciclo. Si herdr no informa el proceso en primer plano, se registra y, tras 3 intentos, se lanza igualmente (`launch-unverified`).
- Con correo sin leer en `inbox/new`, el wake-up se reenvía con espera creciente (15, 30, 60 y 120 s) hasta que el agente lo recoge; los 3 primeros intentos no exigen que herdr marque el panel ocioso. Tras 6 intentos en vano se detiene (verificado) y se relanza al agente. Nunca se escribe en un panel que está en el prompt del shell (agente muerto: se relanza).
- Reglas de seguridad: el último intento de wake-up solo detiene y relanza a un agente tras 30 min de espera (`SWARMFORGE_WAKE_GIVEUP_MS`) y 3 ciclos seguidos en estado ocioso; el primer rol (el specifier, el que habla contigo) nunca se detiene automáticamente y solo recibe texto cuando herdr lo marca ocioso. No se despierta a un agente que aún está arrancando (~30 s), y se detiene como máximo un agente por ciclo. El recordatorio de tarea atascada solo aplica a coder, reviewer y architect, y solo a handoffs con `task`.
- El correo que llega mientras hay una tarea en `in_process` se lee cuando el agente ejecuta `done_with_current`/`ready_for_next`.
- Si una tarea lleva más de 5 min en `in_process` con el agente ocioso y sin respuesta enviada, se le recuerda continuar o ejecutar `done_with_current`. `agents.json` antiguo sigue funcionando (los campos nuevos se rellenan solos).

### `done_with_current` y `--no-reply`

El coder, el reviewer y el architect deben enviar su propio `git_handoff` de la tarea **antes** de correr `done_with_current`. Si no lo hicieron, el script se niega (`REPLY_REQUIRED`, código 2) y no completa nada, para que una feature no quede colgada sin que nadie la reciba. El specifier no está sujeto a esta regla (cierra la cadena) ni las notas. Para un paso que legítimamente termina sin respuesta: `done_with_current --no-reply`.

### Agregar `swarm` al PATH

`swarm` y `swarm.cmd` viven en la raíz de cada proyecto, y los agentes ya los reciben en su `PATH`. Desde tu terminal no hace falta agregarlos: `swarm-kura run|stop|tui|plan` los busca desde cualquier subcarpeta del proyecto.

## Usar OpenCode

Durante `swarm-init` puedes elegir `opencode` para cualquier rol. Para cambiarlo después usá `swarm-kura change` (o editá la fila de `swarmforge/swarmforge.conf`). Por ejemplo:

```text
window coder opencode coder --model provider/model --agent build --auto
```

Los argumentos posteriores al worktree (`--model`, `--agent`, `--auto`, etc.) se pasan directamente a OpenCode. SwarmForge inicia `opencode` en el worktree del rol y entrega las instrucciones de constitución y rol mediante `--prompt`. OpenCode debe estar autenticado/configurado antes de iniciar el swarm; `--auto` aprueba permisos automáticamente y debe usarse solo si lo deseas.

## Usar Hermes

Hermes congela la ruta de una sesión (modelo, provider, reasoning) cuando la crea y **rechaza cambiarla en una reanudación** (`Resume retains gateway session policy; creation overrides are unsupported on resume`). Por eso SwarmForge no usa `-c <nombre> --create-if-missing`: esa vía crea la sesión con los defaults del perfil y después rechaza los flags del rol.

- Arranque en frío: `hermes chat --in <worktree> --provider <p> --model <m> --reasoning <n> --yolo --query-file <prompt>`. La sesión nace con la ruta del rol.
- Reanudación: `hermes chat --in <worktree> --resume latest -q "<wake up>"`. `--in` acota la búsqueda a ese worktree, así que cada rol retoma su propia sesión (verificado: un worktree no toma la sesión más reciente de otro).

Dos consecuencias: cambiar el modelo en `swarmforge/swarmforge.conf` solo aplica a la próxima sesión nueva (la reanudación conserva la ruta congelada), y cada arranque fallido dejaba sesiones basura que se limpian con `hermes sessions list` / `hermes sessions delete <id> --yes`.

Hermes tiene su propio almacén de credenciales, separado del de OpenCode: el provider del rol tiene que estar autenticado **en Hermes** (`hermes auth list`, `hermes setup`), o el agente muere con 401 aunque el comando sea correcto.

Por eso, cuando elegís `hermes` en el wizard, `swarm-init` le pregunta a Hermes qué puede usar de verdad (probe en `swarmforge/scripts/swarm_python/hermes_probe.py`):

```text
Credenciales de Hermes detectadas:
  ✓ openai-codex           ChatGPT or Codex Subscription (verificado con gpt-6.1-sol)
  ✓ opencode-go            OpenCode Go (verificado con qwen3.7-plus)
```

El menú de proveedor y de modelo se arma con lo que el probe devuelve: solo los providers con credencial utilizable, y los modelos que Hermes realmente expone para ese provider (su catálogo propio, no el catálogo estático del swarm).

El probe tiene tres capas, porque ninguna sola alcanza:

1. **La lista de Hermes** (`hermes auth list`) dice qué providers tienen credencial y cuál va a usar el pool. Ojo: el estado que muestra es el **último intento fallido**, no la salud de la credencial — sobrevive al reemplazo de la key, así que un provider sano puede aparecer marcado como fallido.
2. **La verificación real**: el wizard ofrece comprobarlo con una llamada por provider (`hermes chat --source tool --oneshot`, que no deja sesión a la vista). Es la única verdad: un 401/403 significa que la credencial está muerta; cualquier otra respuesta (un modelo deprecado, un modelo que tu plan no cubre) significa que la key **sí** autenticó y el problema es el modelo.
3. **El catálogo del provider**: los modelos salen del caché propio de Hermes. Los curados por el swarm van primero, porque la lista del provider viene sin orden y suele arrancar por modelos ya deprecados.

Cuando un provider falla la verificación, queda fuera de la lista y el wizard imprime el comando exacto para arreglarlo (`hermes auth add`, `hermes auth priority` para promover otra credencial, `hermes auth remove` para borrar la caída). Si el probe no puede correr (sin `python3`, sin Hermes, sin caché de modelos), el wizard cae al catálogo estático de `provider-models.tsv` como siempre.

## Descubrimiento de modelos por agente

Para todos los agentes salvo Hermes (que tiene su probe propio, arriba), `swarm-init` consulta al CLI de cada agente en lugar de confiar solo en `provider-models.tsv` (probe en `swarmforge/scripts/swarm_python/agent_probe.py`). Tres capas: (1) estado de instalación y autenticación, que solo avisa y muestra el comando de login (`claude auth login`, `codex login`, `opencode auth login`, `kiro-cli login`), sin bloquear; (2) listado vivo de modelos; (3) si no hay listado o falla, las filas estáticas del TSV.

| Agente | Autenticación | Listado de modelos |
| --- | --- | --- |
| `claude` | `claude auth status` | no existe comando: se usa el TSV (alias `opus`/`sonnet`/`haiku`) y "Otro" admite cualquier id |
| `codex` | `codex login status` | `codex debug models` |
| `opencode` | `opencode auth list` | `opencode models` (solo providers autenticados, más el gratuito `opencode`) |
| `pi` | `auth.json` y variables de entorno de providers | `pi --list-models` |
| `kiro-cli` | `kiro-cli whoami --format json` | `kiro-cli chat --list-models --format json` |
| `copilot`, `grok` | desconocida | solo TSV |

`codex` se lanza en su pantalla interactiva, sin su servidor compartido (`--no-daemon`, probado con codex 0.164.0), y se reanuda con `codex resume <id>`: el scheduler guarda el id de la sesión que codex creó en ese worktree. El swarm marca como confiables sus propias carpetas solo para ese arranque, sin escribir en `~/.codex/config.toml`, así que no aparece el diálogo "Trust this folder?". Los permisos se saltean solo si la fila del rol lleva `--dangerously-bypass-approvals-and-sandbox` (`swarm-kura change ... --auto-approve`).

`kiro-cli` se lanza como `kiro-cli chat --model <id> [--trust-all-tools] "<prompt>"`; no se reanuda entre reinicios. El probe nunca imprime secretos: solo nombres de credenciales o variables.

### Cuenta de Claude por proyecto

Si usás más de una cuenta de Claude (por ejemplo `CLAUDE_CONFIG_DIR=~/.claude-trabajo` y `~/.claude-personal`), fijá la del proyecto con una línea en `swarmforge/swarmforge.conf`:

```
claude_config_dir ~/.claude-trabajo
```

Todos los agentes `claude` del proyecto arrancan y se reanudan con `CLAUDE_CONFIG_DIR` apuntando ahí, y el daemon busca en esa carpeta las conversaciones que retoma. Después corrés `./swarm` normal, desde cualquier terminal.

No hace falta editar el archivo a mano:

- **Proyecto ya instalado:** parado en el proyecto, `swarm-kura update --claude-config ~/.claude-personal` agrega o cambia la línea. Un `swarm-kura update` sin el flag la conserva. Si tu swarm-kura es anterior a 0.7.1, corré primero `swarm-kura update` solo, para que conozca el flag.
- **Proyecto nuevo:** `swarm-kura init --claude-config ~/.claude-trabajo`. Sin el flag, toma tu `CLAUDE_CONFIG_DIR` si está definida.

Si la carpeta no existe, `./swarm` no arranca; si tu terminal apunta a otra cuenta, avisa y usa la del proyecto. Los demás agentes no cambian.

## Auto-aprobación de permisos

`swarm-init` pregunta si los agentes deben auto-aprobar los permisos de sus herramientas (por defecto, sí). Un swarm desatendido se bloquea si un agente queda esperando confirmación, así que la auto-aprobación es el modo recomendado. Los flags se agregan a cada fila de `swarmforge/swarmforge.conf` según el backend elegido:

| Backend | Flag |
| --- | --- |
| `claude` | `--dangerously-skip-permissions` |
| `codex` | `--dangerously-bypass-approvals-and-sandbox` |
| `copilot` | `--allow-all` |
| `grok` | `--permission-mode bypassPermissions` |
| `hermes` | `--yolo` |
| `opencode` | `--auto` |
| `pi` | (sin flag: no pide permisos por herramienta) |

Ten en cuenta el riesgo: con auto-aprobación, cada agente puede leer, escribir y ejecutar comandos sin confirmación. Los worktrees dan recuperación a nivel git, pero ejecuta el swarm solo en proyectos de confianza. Para una instalación ya inicializada: `swarm-kura change --all --auto-approve` (o `--no-auto-approve` para quitarla).

## Ciclo de agentes

El swarm trabaja por ciclos completos de feature, no por idas y vueltas pequeñas.

```
specifier --una feature del plan---> coder
coder     --cada cambio-------------> reviewer
reviewer  --verdict: fail-----------> coder       (retrabajo; con el tope de rondas escala al architect)
reviewer  --verdict: pass-----------> architect   (siempre)
architect --ajustes-----------------> coder       (vuelve por el reviewer)
architect --arquitectura sana-------> specifier   (feature completa: el swarm publica el PR)
código    --PR + detección de merge + siguiente feature--> coder   (automático, ver "Plan de features")
```

- **specifier**: entrevista al usuario pregunta por pregunta y divide el módulo en features secuenciales de ~400 líneas de código de producción (ver "Plan de features").
- **coder**: recibe de cualquier rol, implementa la feature que recibe (más la visión general del plan), la prueba con tests de comportamiento (integradores, en el lenguaje de la especificación; sin test-first obligatorio) y entrega siempre al reviewer.
- **reviewer**: revisa contra la especificación como base absoluta, ejecuta los tests, se conecta a APIs y bases reales, cubre lo que falte, y reenvía al architect cuando la revisión pasa. Todo `git_handoff` del reviewer lleva el header obligatorio `verdict: pass|fail` y el ruteo sale de ahí: `pass` va solo al architect, `fail` va solo al coder (salvo al llegar al tope de rondas, ver abajo).
- **architect**: revisa la arquitectura completa, código muerto y ubicación de archivos; manda ajustes al coder o la señal de cierre al specifier.

El ruteo no es solo una convención de prompts: `swarm_handoff` rechaza los handoffs que salen del ciclo.

### Equipo de 2 agentes

Con modelos cada vez más capaces, cuatro especialistas pasándose el trabajo suman idas y vueltas y contexto perdido. `swarm-kura init` ofrece un equipo de dos generales con más responsabilidad y más autonomía:

```
specifier: entrevista -> plan -> aprobación -> swarm-kura plan start <id> (todo su grupo)
specifier: implementa el grupo de features y lo prueba de verdad --un handoff por feature--> reviewer
reviewer:  revisa, arregla, prueba de verdad, arquitectura y seguridad
reviewer  --verdict: fail--> specifier   (solo lo que el reviewer no puede resolver solo)
reviewer  --verdict: pass--> specifier   (feature completa: el swarm publica el PR)
```

- **specifier** (specifier + coder): entrevista, escribe el plan e implementa. Trabaja en su propio worktree (`.worktrees/specifier`) o, en un grupo de 2 o 3 features, lanza un `swarm-coder` por feature, cada uno en su carpeta `.worktrees/wave-N`. El plan sigue en `.swarmforge/plan/` del checkout principal, que ningún agente toca. Si el proyecto no tiene CI que corra sus tests, ofrece agregarlo al plan. Inicia el primer grupo con `swarm-kura plan start <id>`; los siguientes arrancan solos cuando mergeás todos los PR del actual.
- **reviewer** (reviewer + architect): dueño de la corrección, la arquitectura y la seguridad. Con un grupo lanza un `swarm-feature-reviewer` por feature a la vez y después revisa arquitectura y seguridad y da un veredicto y un PR por feature. Arregla él mismo lo que encuentra y devuelve con `verdict: fail` solo lo que no puede resolver (una especificación mal leída, comportamiento faltante, una decisión del usuario); al llegar al tope de rondas el swarm no acepta más `fail` y el reviewer cierra la feature.
- Los dos investigan en la web (`latest-practices`, `modern-web-guidance`).

En los dos equipos, aprobar sin tocar nada es un resultado normal (un defecto es algo que rompe la especificación, rompe otra cosa o abre un agujero de seguridad) y cada verificación corre una sola vez.

El equipo se elige solo al instalar (`--team 4|2` o el menú). `swarm-init --update` conserva el del proyecto: detecta el dúo porque `swarmforge.conf` tiene `specifier` y `reviewer` sin `coder` ni `architect`, y aplica sus prompts (`template/teams/duo/`).

### Historial de cada agente

Todo `git_handoff` (salvo el del specifier al despachar una feature) lleva, después de los headers, un resumen para el humano con `## Cambios` (al menos un ítem: archivo, qué cambió y por qué), `## Decisiones` y `## Pendientes`; una revisión fallida usa `## Defectos`. `swarm_handoff` rechaza el borrador sin él. El daemon guarda cada entrega en `.swarmforge/history/history.jsonl` y en un `.md` legible por tarea (`.swarmforge/history/<tarea>/NNN-<de>-to-<para>.md`), y el scheduler guarda la última pantalla de cada rol al terminar un turno (`.swarmforge/history/last/<rol>.txt`), sea cual sea el agente. La TUI muestra los últimos mensajes y la última respuesta del rol elegido en el panel de detalle; `h` abre todo.

### Estados, avisos y roles estacionados

- La TUI toma el estado de cada rol (trabajando, esperando, bloqueado) de herdr, por el pane del rol. Cuando un agente pide confirmación suena un aviso, aunque estés dentro de la terminal de otro agente, y se repite cada 2 minutos mientras siga esperando (`SWARMTUI_REMIND_MS`, `0` avisa una sola vez).
- Al arrancar, el swarm instala la integración de herdr de cada agente configurado que la tenga (`claude`, `opencode`, `codex`, `copilot`, `grok`, `hermes`, `pi`), para que el estado lo informe el agente y no se adivine leyendo la pantalla. `kiro-cli` no tiene integración: su estado depende de la lectura de pantalla y puede tardar en reflejarse.
- Los roles se estacionan al quedar libres. El specifier, que conversa con vos, se estaciona tras 2 minutos inactivo sin trabajo pendiente (`SWARMFORGE_SPECIFIER_IDLE_MS`), contados desde que salís de su terminal; cuando le llega trabajo o le das `Enter` en la TUI, retoma su sesión.
- Mientras estás dentro de la terminal de un agente (desde la TUI), el swarm nunca lo detiene ni escribe en ella, aunque el agente figure inactivo porque está esperando que leas o escribas. Si le llega trabajo mientras tanto, el aviso se escribe cuando salís.

## Subagentes, modelos y MCP

Cada subagente recibe solo el encargo que escribe quien lo lanza (feature, worktree y commit base, objetivo, archivos, decisiones, qué probar y con qué comando, qué buscar y guardar en Engram, cómo reportar), nunca la constitución. No hacen commit ni handoffs.

| Subagente | Lo lanza (equipo de 2) | Para qué |
| --- | --- | --- |
| `swarm-coder` | specifier, reviewer | Implementa una feature o una parte acotada. |
| `swarm-feature-reviewer` | reviewer | Prueba una feature, arregla los defectos reales o responde "no defects". |
| `swarm-breaker` | specifier, reviewer | Opcional: intenta romper entradas externas, datos guardados o concurrencia. Devuelve fallos reproducidos y no arregla. |
| `swarm-architect` | reviewer | Solo arquitectura, cuando cambian módulos, dependencias o estructura. |
| `swarm-repo-explorer` | specifier (los dos equipos) | Investigación del repositorio, solo lectura. |

**Modelo de los subagentes.** Una línea por CLI en `swarmforge/swarmforge.conf`:

```text
subagent_model claude sonnet
```

Sin la línea, los subagentes de `claude` usan `sonnet` y los de los demás CLI heredan el modelo del rol. `subagent_model claude inherit` lo desactiva. Solo `claude`, `codex`, `kiro-cli` y `opencode` tienen subagentes nativos; con otro CLI el agente hace ese trabajo él mismo.

**Servidores MCP.** Donde el CLI lo permite (tabla de abajo), los agentes del swarm arrancan sin tus servidores MCP. Los permitidos se declaran en `swarmforge/mcp.json` (opcional):

```json
{"mcpServers": {"nombre": {"command": "...", "args": []}}}
```

| CLI | Qué pasa con lo que no está permitido |
| --- | --- |
| `claude` | Bloqueado, incluidos los conectores de claude.ai. Las definiciones permitidas salen de `mcp.json`. |
| `codex` | Se desactiva cada servidor de tu `config.toml` (global y del proyecto) cuyo nombre no esté permitido. Los que vienen de plugins o perfiles no se bloquean. |
| `opencode` | Se desactiva cada servidor de tu configuración (global y del proyecto) cuyo nombre no esté permitido. |
| `pi` | Si hay alguno que bloquear, pi arranca sin soporte MCP (tampoco los permitidos) y conserva solo las extensiones integradas y las de `~/.pi/agent/extensions`. |
| `kiro-cli` | No carga tu `mcp.json`; recibe solo los permitidos (con tu definición, si la tenés). |
| `hermes`, `copilot`, `grok` | No se pueden bloquear: `./swarm` muestra una advertencia con los servidores. |

**Dónde va el prompt del rol.** `claude`, `codex`, `kiro-cli`, `pi` y `grok` reciben la constitución y el rol como instrucciones de sistema. `opencode`, `hermes` y `copilot` los siguen recibiendo como primer mensaje, igual que `codex` cuando se ejecuta por un shim `.cmd` en Windows.

## Plan de features

El specifier no entrega el módulo entero: lo divide en features. En el equipo de 4 agentes son **secuenciales** y las entrega al coder de a una.

**Grupos (equipo de 2 agentes).** El campo opcional `"group": "<slug>"` de cada feature agrupa hasta 3 que se construyen en paralelo: van seguidas en `plan.json`, no dependen entre sí y sus `allowed_paths` no se pisan (tests y docs incluidos). Los contratos y esquemas compartidos van primero, en su propio grupo. Una feature sin `group` es un grupo de una y funciona como siempre.

- `swarm-kura plan start <id>` inicia todas las features pendientes del grupo sobre el mismo commit base. Con 2 o 3, cada una tiene su worktree `.worktrees/wave-1`..`wave-3`.
- Hay un handoff por feature. El swarm los retiene hasta que ninguna del grupo está en `coding` y entonces el reviewer los recibe juntos; un `fail` devuelve solo esa feature. Para estas features el mensaje dice `work_in <carpeta> <commit>` en vez de `merge_and_process`: no hay merge, se trabaja en esa carpeta.
- Cada feature tiene su PR. El siguiente grupo empieza cuando están mergeados todos los del actual, en cualquier orden.

**Defectos, lecciones y pendientes.** El reviewer puede declarar `defects: <tipo>=<n>,...` (por ejemplo `hostile-input`, `migration`, `background-failure`, `library-defaults`, `security`, `spec`); queda en la feature y se ve en `plan status`. Por cada tipo guarda una lección en Engram (`lessons/<tipo>`), que quien implementa lee antes de escribir. Los `## Pendientes` de todos los handoffs se juntan en `.swarmforge/backlog.md`.

**Chequeo de GitHub al aprobar.** Si `origin` es de GitHub, `plan approve` comprueba que `gh` esté instalado, con sesión y con permiso de push; si no, explica cómo arreglarlo y no aprueba. Sin red solo avisa. `--skip-gh-check` lo saltea.

1. El specifier te entrevista (una pregunta a la vez) y escribe el plan en `.swarmforge/plan/` del proyecto: `plan.json`, `decisions.md` (registro de la entrevista), `general.md` (visión general compartida) y `features/NN-<id>.md` (una por feature, numeradas en el orden en que se construyen: `01-...`, `02-...`).
   - **Las features van en orden de lectura.** En `plan.json` cada feature aparece después de todas las de su `depends_on`, y su archivo lleva ese número. `validate` rechaza una feature listada antes que una de la que depende y un archivo cuyo número no coincide. `swarm-kura plan renumber` ordena las features por dependencias (respetando el orden escrito cuando es válido), renombra los archivos y escribe la lista "Orden de lectura" en `general.md`. Los planes ya aprobados con nombres sin número siguen funcionando.
   - **La entrevista es obligatoria y se verifica en código.** Primero entrevista el módulo **entero** (objetivo de negocio, consumidores, datos, modos de fallo, integraciones, restricciones, definición de "hecho") y recién después lo parte en features. Mientras no termine, no puede escribir `plan.json`, `general.md` ni `features/`; un pedido vago como "armá el plan" no la saltea. Cada pregunta cerrada queda en `decisions.md` como `## D<n>: <pregunta>` seguida de una línea `Decision: <respuesta>` (y `Why:` opcional). `swarm-kura plan validate` y `swarm-kura plan approve` fallan si faltan decisiones: por defecto el mínimo es 5, ajustable con `min_decisions` (entero >= 0) en `plan.json`. `decisions.md` entra en el hash de la aprobación: editarlo después obliga a re-aprobar. Los planes **ya aprobados** antes de este cambio no se traban: el handoff al coder sigue validando la estructura clásica y el hash de aprobación, pero **no** exige `decisions.md` ni las secciones nuevas. Esas exigencias aplican solo a `swarm-kura plan validate` y `swarm-kura plan approve`; para re-aprobar un plan viejo hay que escribir `decisions.md` con al menos N entradas `## D<n>:`, agregar las 5 secciones a cada feature y volver a ejecutar `swarm-kura plan approve`. Los ids `D<n>` deben ser únicos, y las respuestas vacías o de relleno (`TBD`, `<respuesta>`, `[completar]`, `none`, `n/a`) no cuentan; el error nombra las rechazadas. La respuesta puede empezar en la línea siguiente a `Decision:`.
   - **~400 líneas limita el CÓDIGO de cada feature, nunca el detalle de la especificación.** Un archivo de feature corto no es una especificación completa: cada `features/NN-<id>.md` debe tener las secciones `## Behavior`, `## Edge cases`, `## Acceptance examples`, `## Out of scope` y `## Files`, todas con contenido (nombres, campos, firmas y rutas exactos; ejemplos entrada -> salida). `validate` falla si falta una sección o está vacía. El tamaño de los archivos del plan sigue generando solo advertencias.
2. Revisas la división y, si está bien, la apruebas tú desde tu terminal con `swarm-kura plan approve`. El comando se niega a correr dentro de un agente, y mientras el plan esté en `draft` el swarm rechaza cualquier handoff del specifier al coder.
3. El specifier entrega **solo la siguiente feature lista** (`task:` = id de la feature). El swarm rechaza el handoff si no hay plan aprobado, si el id no existe, si la feature no está `pending`, si sus dependencias no están `merged` o si hay otra feature en curso. Al encolarse, la feature pasa a `coding`. La aprobación guarda un hash del contenido del plan (sin los estados) en `~/.swarmforge/approvals/`; si el specifier modifica `plan.json` o algún `.md` después de aprobar, el handoff se rechaza hasta que vuelvas a ejecutar `swarm-kura plan approve`. Es un control de integridad, no una barrera de seguridad.
4. El coder ve la visión general más solo el slice de su feature; nunca las demás.
5. Cuando el architect da una feature por completa, **el código** (no un agente) la publica: sube el commit final a la rama `swarm/<plan>/<feature>` (sin tocar tu checkout, sin `--force`, nunca a la rama base) y abre un PR hacia la rama base con `gh pr create`. La rama base es la que tenías activa al ejecutar `plan approve` (queda en `base_branch` de `plan.json`). El PR lleva resumen, criterios de aceptación como checklist, métricas informativas (líneas de producción frente a ~400, archivos fuera de `allowed_paths`), rondas de revisión, enlace al PR anterior y el reporte del architect.
6. **Las features esperan a que tú mergees cada PR.** El swarm nunca mergea ni pushea a la rama base. El demonio revisa cada 30 s (`SWARMFORGE_PLAN_POLL_S`) si el PR quedó `MERGED` (con `gh pr view`) o si el commit final ya es alcanzable desde `origin/<rama base>`; al detectarlo marca la feature `merged`, hace `git fetch`, avanza tu checkout con fast-forward (solo si está limpio y en la rama base), reinicia las ramas `swarmforge-<rol>` de los worktrees (solo si están limpios y sin trabajo pendiente; si no, reintenta en el siguiente ciclo sin perder nada) y entrega solo la siguiente feature al coder pasando por la misma validación del handoff manual. Con la última feature mergeada el plan pasa a `done`. El specifier recibe una nota corta en cada paso.
   - **Sincronización antes de despachar:** el despacho de la siguiente feature y la sincronización van juntos. Tras detectar el merge, el código hace `git fetch`, avanza tu checkout con fast-forward (solo si no tiene cambios en archivos versionados) y reinicia los worktrees ociosos al tip de la rama base; el handoff usa ese commit post-merge. La sincronización es **por rol**: un worktree trabado ya no deja a los demás en la base vieja. Solo el worktree del **coder** bloquea el despacho (es el que construye la feature siguiente): si está trabado, el despacho queda pendiente (queda en `.swarmforge/logs/plan-flow.log` como `sync-deferred ... NOT dispatched`) y se reintenta en el siguiente ciclo sin perder nada. Los demás roles bloqueados se registran (`worktree-blocked`), se avisa al specifier con una nota y se reintentan en los ciclos siguientes hasta que se los puede mover. Las carpetas sin versionar `swarmforge/` y `.swarmforge/` que el swarm copia en cada worktree **no** cuentan como cambios; cualquier otro archivo sin versionar o modificado sí bloquea. Si tu checkout principal tiene cambios, no se toca y el specifier recibe una nota, pero el commit del handoff sigue siendo el tip de la base.
   - **La feature arranca sobre la base, no sobre la historia vieja:** el commit base de la feature se toma del `commit:` del handoff (después de comprobar que es el tip de la rama base recién consultada), no del HEAD que el checkout del specifier tenga en ese momento. Y antes de encolar la feature, el swarm comprueba que el worktree del coder descienda de ese commit: si está atrasado lo adelanta con fast-forward, si tiene la historia vieja del merge por squash lo reinicia (guardando los commits anteriores en `refs/swarmforge/backup/<rol>/<fecha>`) y si tiene trabajo propio que no está en la base **rechaza el handoff** con un mensaje claro. Así el problema aparece al **empezar** la feature y no al publicar el PR, cuando el ciclo entero de código/revisión/arquitecto ya se gastó. Cuando el coder entrega su trabajo, si el commit no desciende del commit base el swarm avisa (en el handoff al reviewer) para que rebase antes de terminar la revisión.
   - **Commit obsoleto rechazado:** el specifier debe correr `git fetch origin --prune` y `git pull --ff-only` antes de cada handoff al coder. `swarm_handoff` repite el `fetch` y rechaza un `commit:` del specifier que quede detrás de `origin/<base_branch>` (o de la rama base local si no hay remoto). Si no hay remoto, no hay red o el `fetch` falla, avisa y deja pasar. `SWARMFORGE_SKIP_BASE_CHECK=1` lo desactiva (pruebas).
   - **Seguridad del flujo:** la rama base y la URL de `origin` quedan fijadas al ejecutar `plan approve`; si cambian, el swarm se niega a pushear y avisa. Las respuestas de `gh` solo se aceptan si coinciden con la rama base, la rama `swarm/...` y el commit publicado. Antes de mover una rama `swarmforge-<rol>` con commits locales sin integrar se crea una copia en `refs/swarmforge/backup/<rol>/<fecha>`. El trabajo de git/gh corre en un hilo aparte del demonio, con reintentos cada vez más espaciados (hasta 5 min) si algo falla. Si un PR se cierra sin mergear, el specifier recibe una nota y la feature se republica con `swarm plan publish <id>`. Sin `gh` autenticado los merges por squash o rebase no se detectan (el commit no queda alcanzable): corré `swarm plan set-status <id> merged`; en ese caso el swarm avanza tu checkout pero no reinicia los worktrees ni despacha solo la siguiente feature.
7. Si no hay `origin`, el push falla o falta `gh`, el demonio no se cae: lo registra en `.swarmforge/logs/plan-flow.log`, avisa al specifier con una nota y la feature queda en `awaiting_merge`. Corrige la causa y ejecuta `swarm-kura plan publish <id>`.

Los estados se mueven solos con los handoffs de la feature (solo para tareas cuyo `task:` es el id de una feature del plan; el trabajo fuera del plan no se toca):

| Handoff | Cambio de estado |
| --- | --- |
| specifier -> coder | `pending` -> `coding` (guarda el `base_commit`) |
| coder -> reviewer | `coding` -> `review` |
| reviewer (`fail`) -> coder | `review` -> `coding` y `review_rounds` + 1 |
| reviewer (`pass`) -> architect | `review` -> `arch` |
| architect -> coder (ajustes) | `arch` -> `coding` |
| architect -> specifier | `arch` -> `awaiting_merge` (el swarm publica el PR; `awaiting_merge` = PR abierto) |
| PR mergeado (detectado por el demonio) | `awaiting_merge` -> `merged`, y la siguiente feature pasa a `coding` |
| tú: `set-status <id> merged` | alternativa manual si la detección no ve el merge |

- **Tope de rondas de revisión**: `plan.json` acepta `max_review_rounds` (entero >= 1, por defecto 3). Al alcanzarlo, un `verdict: fail` ya no vuelve al coder: el swarm lo acepta solo si va al architect, marca la feature con `escalated: true` y el architect decide si corrige los defectos restantes o los acepta y los informa al specifier. El contador se reinicia al reservar la feature y cuando una feature `awaiting_merge` se reabre a `coding`; el retrabajo `arch` -> `coding` lo conserva.
- **Métricas informativas**: en coder -> reviewer el swarm calcula con git las líneas de producción cambiadas (sin tests, lockfiles, `docs/*.md` ni archivos de datos como `.json`, `.yaml`, `.csv` o `.svg`) y los archivos fuera de `allowed_paths`, las guarda en `feature.metrics`, las muestra en el stderr del coder y las agrega al handoff del reviewer como bloque `Plan check:`. Son solo advertencias: nunca rechazan un handoff ni cortan el trabajo del coder.
- **Ajustes de entrega** en `plan.json` (booleanos, por defecto `true`): `auto_publish` publica el PR automáticamente y `auto_next` despacha la siguiente feature tras el merge; con `false` esos pasos quedan manuales (`swarm-kura plan publish <id>`, o el specifier entrega la feature). También `base_branch` (rama destino de los PR). Son ajustes de entrega, no alcance: cambiarlos **no** invalida la aprobación, igual que los estados y los campos de ejecución (`final_commit`, `pr_url`, `published_at`, `merge_commit`).
- Mientras exista un plan, un `note` del specifier al coder solo se acepta si hay una feature en curso (`coding`, `review` o `arch`); el trabajo nuevo solo entra por el handoff de una feature aprobada.
- `set-status` valida los saltos contra la tabla de arriba (y que no haya dos grupos en curso); para reparar un estado a mano usa `--force`.

Comandos (se ejecutan desde la raíz del proyecto o desde cualquier worktree; el plan siempre se lee del checkout principal):

| Comando | Qué hace |
| --- | --- |
| `swarm-kura plan validate` | Valida el plan: errores (campos, ids duplicados, dependencias inexistentes o en ciclo, criterios vacíos, archivos faltantes, `decisions.md` con menos decisiones que `min_decisions`, secciones obligatorias ausentes o vacías en una feature) y advertencias de tamaño. |
| `swarm-kura plan show` | Muestra el plan completo. |
| `swarm-kura plan status` | Cada grupo con cuántas de sus features están mergeadas; por feature, estado, id, commits, PR, líneas, worktree y defectos; y el próximo grupo. Sin grupos, la lista de features y la próxima lista. |
| `swarm-kura plan renumber` | Ordena las features por dependencias, numera sus archivos (`01-<id>.md`...) y actualiza el orden de lectura en `general.md`. Si el plan estaba aprobado, hay que re-aprobarlo. |
| `swarm-kura plan publish <id>` | Publica (o reintenta publicar) una feature en `awaiting_merge`: sube el commit y abre el PR. Solo una persona. |
| `swarm-kura plan sync` | Revisa ahora mismo si hay PR mergeados, sincroniza y despacha la siguiente feature. Solo una persona. |
| `swarm-kura plan rebase <id>` | Devuelve una feature trabada a `pending` y pone el worktree del coder sobre la base (los commits que se pierden quedan en `refs/swarmforge/backup/`). Es la recuperación soportada cuando una feature no se puede publicar o quedó con una base vieja. Solo una persona. |
| `swarm-kura plan approve` | Valida, comprueba `gh` (`--skip-gh-check` lo saltea) y aprueba el plan. Solo lo puede ejecutar una persona. |
| `swarm-kura plan set-status <id> <estado> [--force]` | Cambia el estado de una feature (`pending`, `coding`, `review`, `arch`, `awaiting_merge`, `merged`). Rechaza saltos ilegales (p. ej. `pending` -> `merged`) salvo con `--force`. Solo una persona. |

## Herramientas Gherkin por plataforma

La plantilla trae las herramientas (`gherkin-parser`, `gherkin-mutator`, `gherkin-ir-dry-checker`) en `template/toolchain/<os>-<arch>/bin/`, donde `<os>` es `linux`, `darwin` o `windows` y `<arch>` es `x64` o `arm64`. `swarm-init` (instalación y `--update`) detecta la plataforma del equipo, copia **solo** el build que corresponde a `.swarmforge/toolchain/bin` y anota el resultado en `.swarmforge/toolchain/PLATFORM`. Si mueves el proyecto a otro SO, `swarm-init --update` reinstala el build correcto.

Builds precompilados incluidos: `linux-x64`, `linux-arm64`, `darwin-arm64`, `darwin-x64` y `windows-x64` (en Windows son `.exe`; Git Bash los resuelve por el nombre sin extensión). Para cualquier otra plataforma (`windows-arm64`) `swarm-init` compila las herramientas desde `vendor/acceptance-pipeline-specification` con `scripts/build_toolchain.sh`, siempre que Go esté en el `PATH`. Sin Go (o si faltan `scripts/build_toolchain.sh` o `vendor/`, que deben estar junto a `swarm-init`) avisa qué falta y cómo arreglarlo y sigue la instalación sin fallar: **si ya había un toolchain instalado se conserva tal cual** (nunca se reemplaza por uno vacío ni incompleto) y `PLATFORM` solo se escribe tras una instalación correcta. Antes de reemplazar, `swarm-init --update` copia el toolchain anterior (`bin/` y `PLATFORM`) a `.swarmforge/backup-<fecha>/.swarmforge/toolchain`. A mano: `scripts/build_toolchain.sh <triple> [carpeta-bin]`, por ejemplo `scripts/build_toolchain.sh darwin-arm64 .swarmforge/toolchain/bin`.

Al arrancar, `./swarm` **ejecuta** cada herramienta (`--version`, con timeout corto y sin shell) y la clasifica como `ok`, `missing` o `wrong-platform`/`not-executable`. Si alguna no sirve, avisa con el SO/arquitectura detectados, indica cómo arreglarlo (`swarm-init --update` o `scripts/build_toolchain.sh <triple>`, y si `PLATFORM` no coincide con el equipo, lo menciona) y deja el detalle en `.swarmforge/toolchain-check.txt`; no es fatal (los proyectos sin Gherkin no la necesitan). El specifier lee ese archivo y, si hay herramientas inutilizables, no genera `.feature` y lo deja dicho en `general.md`.

Alternativa: correr el swarm dentro de WSL/Linux, donde el build `linux-x64` funciona tal cual. En Windows se prefiere `<herramienta>.exe` o `.cmd` sobre el archivo sin extensión, así que también sirve un wrapper propio, por ejemplo `.swarmforge/toolchain/bin/gherkin-parser.cmd`:

```
@wsl gherkin-parser %*
```

Las herramientas se prueban en paralelo (timeout de 3 s cada una; si una se cuelga se mata su árbol de procesos). Si una herramienta se resuelve desde el `PATH` y no desde `.swarmforge/toolchain/bin`, el aviso y `.swarmforge/toolchain-check.txt` lo indican junto con la ruta usada. El swarm no descarga binarios por su cuenta.

Para refrescar los precompilados (mantenimiento): `scripts/build_toolchain.sh linux-x64` y `scripts/build_toolchain.sh windows-x64` (o `--all`) reescriben `template/toolchain/<triple>/bin`. Los binarios se marcan como `binary` en `.gitattributes` para que Git no los altere.


## Arquitectura de los proyectos

Todos los roles reciben el artículo compartido `swarmforge/scripts/shared-articles/architecture.prompt`:

- El código de producción va en `src/`, agrupado por dominio. Los tests van en una carpeta `tests/` separada que espeja `src/` (`src/http/auth.ts` → `tests/http/auth.test.ts`), y los helpers y fixtures en `tests/support/`. Se respetan las convenciones obligatorias de cada lenguaje: en Go los `_test.go` van junto a su paquete, y en Maven/Gradle se usan `src/main` y `src/test`.
- Cada proyecto tiene un `ARCHITECTURE.md` en la raíz, versionado con el código y escrito para un desarrollador nuevo. Explica qué hace el sistema, el layout de carpetas, los módulos y la dirección de sus dependencias, los sistemas externos, las convenciones y las decisiones numeradas (`A1`, `A2`…). El coder lo actualiza en el mismo commit que lo deja desactualizado, el reviewer lo marca como hallazgo si quedó viejo y el architect lo revisa en cada feature.
- Un proyecto que ya tiene un layout establecido lo conserva: el código nuevo sigue ese layout y la diferencia queda escrita en `ARCHITECTURE.md`. Los archivos existentes no se mueven salvo que el plan tenga una feature para eso.
- Las reglas propias de un proyecto van en `swarmforge/architecture.local.md` (opcional, local, no se commitea). Se cargan después del artículo, así que tienen prioridad, y `swarm-kura update` no las toca.

## Nada del swarm en los commits

Los proyectos solo publican su propio código. El swarm nunca agrega nada suyo a la historia ni a un PR:

- **`.git/info/exclude`**, no `.gitignore`: `swarm-kura init`, `swarm-kura update` y cada arranque del swarm agregan ahí `.swarmforge/`, `.worktrees/`, `swarmforge/`, `/features/`, `/acceptance/`, `/swarm` y `/swarm.cmd`. Ese archivo es local y cubre todos los worktrees; el `.gitignore` se publica, por eso ya no se toca (y se le quitan las líneas que versiones anteriores habían escrito).
- **Hook `pre-commit` local** (`.git/hooks/pre-commit`, nunca se publica): rechaza un commit que incluya esas rutas, incluso con `git add -f`. Si el proyecto ya tiene su propio `pre-commit` o usa `core.hooksPath` (husky), no se toca.
- **Control antes del PR**: si el commit final de una feature cambia alguna de esas rutas, el swarm no lo sube y avisa qué archivos son.
- **Gherkin y acceptance locales**: los `.feature` y el pipeline de acceptance (steps, runtime, tests generados) viven en `.swarmforge/acceptance/` de cada worktree. El swarm copia esa carpeta del que envía al que recibe en cada handoff, así reviewer y architect prueban lo mismo que el coder. Lo que prueban los criterios de aceptación se cubre además con los tests propios del proyecto en `tests/`, que sí se commitean.

Una ruta que el proyecto ya trackea a propósito (por ejemplo un `features/` propio) queda fuera de estas reglas.

## Notas de uso

- **Esfuerzo del specifier**: es el rol que entrevista y escribe las especificaciones de las que depende todo lo demás, así que `swarm-init` propone `high` (en vez de `medium`) como esfuerzo por defecto para el specifier. Se aplica a los agentes que aceptan `--effort`/reasoning (p. ej. `claude`, `codex`).
- **`swarm` en el PATH de los agentes**: el comando de lanzamiento agrega la raíz del proyecto al **final** del `PATH` de cada agente, para que puedan ejecutar `swarm plan status`, etc., sin que nada del proyecto tape comandos del sistema. Los agentes ya existentes lo reciben al relanzarse.
- **Un solo repositorio**: el swarm trabaja sobre un único repo. Si el trabajo toca otros repos, el specifier debe escribir la parte del otro repo como un archivo de especificación (por ejemplo `bk-repo-spec.md`) para implementarla allí por separado, en vez de intentar tocar ambos desde este swarm.

## Memoria compartida (engram)

Los cuatro roles comparten memoria de proyecto mediante [Engram](https://github.com/Gentleman-Programming/engram), un binario Go agnóstico de agente con CLI, MCP y SQLite+FTS5 local. `engram` es requisito obligatorio: `swarm_cli.py` corre `require("engram")` junto con `herdr` y `git`, así que `./swarm` no arranca si falta.

- `./swarm` exporta `ENGRAM_PROJECT` para cada workspace de herdr, con el mismo valor (el nombre del directorio raíz del proyecto) para los cuatro roles y sus cuatro worktrees distintos. Esto evita que la detección automática de Engram por directorio de trabajo (`cwd`) invente un proyecto de memoria diferente por worktree.
- Los agentes usan la CLI de `engram` (`engram context`, `engram search`, `engram save`, ...) en vez de depender de que cada backend tenga configurado el servidor MCP: `grok` y `hermes` no tienen soporte oficial de Engram, así que la CLI es el único camino que funciona igual para los siete backends soportados.
- El protocolo completo (cuándo orientarse, cuándo guardar, cómo usar `topic_key`) vive en `template/swarmforge/scripts/shared-articles/memory.prompt` y lo obedecen los cuatro roles vía la constitución.
- Bootstrap de un proyecto nuevo: si `engram search ... --project "$ENGRAM_PROJECT"` no devuelve nada, el specifier es quien crea la primera memoria (`engram save "Project overview" ... --type architecture --topic architecture/overview --project "$ENGRAM_PROJECT"`) una vez aprobada la primera spec. Ese primer `save` es lo que da de alta el proyecto en Engram; el resto de los roles lo encuentran después solo por compartir el mismo `ENGRAM_PROJECT`, sin que el handoff tenga que transportar el contenido de la memoria.
- `--project "$ENGRAM_PROJECT"` es obligatorio en cada llamada a `engram`: lo comprobé contra una instalación real y sin el flag explícito, `save`/`search`/`context` no aíslan por proyecto (un `save` sin `--project` queda huérfano, sin proyecto asignado). El env var por sí solo no alcanza.

## Configuración por rol

`swarm-init` pregunta para `specifier`, `coder`, `reviewer` y `architect`, en este orden: backend (`claude`, `codex`, `copilot`, `grok`, `opencode` o `pi`), modelo y nivel de thinking/effort. Los cuatro roles pueden usar backends distintos.

Al elegir OpenCode, aparece un menú de modelos legible (por ejemplo, `OpenCode Go — Kimi K3`); el inicializador guarda internamente su identificador canónico sin espacios (`opencode-go/kimi-k3`). El catálogo local está en `provider-models.tsv` (columnas `agent`, `provider`, `provider_label`, `model_id`, `model_label`; cubre los siete agentes soportados, no solo OpenCode); se actualiza deliberadamente en `swarm-local`, no mediante una descarga durante la inicialización.

Para los roles `pi`, el inicializador guarda el modelo como `openai-codex/modelo`, por ejemplo `--model openai-codex/gpt-5.6-terra`; así Pi resuelve explícitamente el proveedor Codex y no hereda Azure como predeterminado. Pi usa `--thinking`, Claude usa `--effort` y Codex usa `-c model_reasoning_effort=...`. OpenCode, Copilot y Grok reciben el modelo; sus opciones de razonamiento dependen de su configuración/proveedor y puedes añadir sus flags específicos manualmente a `swarmforge.conf`.

`template/` es la fuente de verdad de las configuraciones compartidas. Los cambios de un proyecto ya inicializado no modifican esta plantilla.
