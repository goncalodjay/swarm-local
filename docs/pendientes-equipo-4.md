# Pendientes para el equipo de 4

El equipo de 4 (specifier → coder → reviewer → architect) no recibe hoy los cambios del equipo de 2. Si se vuelve a usar, aplicar esto primero.

## Propiedades críticas en lugar de mutación total (2026-12-22, rama `feat/critical-properties`)

En el equipo de 2:

- El specifier puede escribir en cada slice una sección opcional `## Critical properties`: hasta 3 reglas que la feature nunca debe romper (`template/teams/duo/swarmforge/roles/specifier.prompt`).
- El reviewer usa la skill `critical-properties` (`template/swarmforge/bank/skills/critical-properties/SKILL.md`): property tests (Hypothesis, fast-check) solo sobre esas reglas, triage de cada contraejemplo y mutación dirigida a las funciones que las implementan, con tope. Ya no corre mutación sobre todo el diff.
- Se quitó la mutación de Gherkin (`gherkin-mutator`, `--level soft`) del reviewer y de la secuencia de verificación final.
- El reviewer puede agregar la librería de property testing y la herramienta de mutación como dependencias de desarrollo sin preguntar (excepción en `constitution/articles/project.prompt` del dúo).

Para el equipo de 4 habría que:

1. `template/swarmforge/roles/specifier.prompt`: agregar la sección opcional `## Critical properties` al formato del slice.
2. `template/swarmforge/roles/reviewer.prompt` (dueño de property testing y mutación en ese equipo): reemplazar la mutación de los archivos cambiados, los property tests "where useful" y la mutación de Gherkin por la skill `critical-properties`.
3. `template/swarmforge/roles/coder.prompt` y `architect.prompt`: quitar las menciones a la mutación de Gherkin, si las hay.
4. `template/swarmforge/bank/assignments.tsv`: asignar `critical-properties` al reviewer.
5. `template/swarmforge/constitution/articles/project.prompt`: la misma excepción para instalar la librería de propiedades y la herramienta de mutación.
6. `template/swarmforge/scripts/shared-articles/engineering.prompt` lo comparten los dos equipos: cuando ninguno use `gherkin-mutator`, quitar sus reglas de ahí y de `deps.py` (`TOOLCHAIN_TOOLS`).

## Sin Gherkin (2026-12-22, misma rama)

En el equipo de 2 se sacó Gherkin entero: los Acceptance examples quedan como texto "entrada → salida esperada" en el slice y cada uno se prueba con un test de comportamiento de la suite del proyecto. El specifier ya no escribe `.feature` ni arma el generador, el runtime y los step handlers en `.swarmforge/acceptance/`; el reviewer ya no compara el `.feature` con el slice. `swarm-init` no instala el toolchain de Gherkin para `--team 2` y borra el que haya dejado una instalación vieja.

Para el equipo de 4: quitar el `.feature`, `gherkin-ir-dry-checker`, `toolchain-check.txt` y la sección Acceptance Pipeline de sus prompts, y sacar la condición `TEAM == 2` de `install_toolchain` en `swarm-init`.

Cuando ningún equipo use Gherkin, borrar el código compartido: `acceptance_sync.py` (y su llamada en `handoffd.py`), `TOOLCHAIN_TOOLS`/`check_toolchain` en `deps.py`, `report_toolchain` en `swarm_cli.py`, la copia del toolchain en `git_ops.py`, `install_toolchain` y `host_triple` en `swarm-init`, `scripts/build_toolchain.sh`, `template/toolchain/`, `vendor/acceptance-pipeline-specification`, el paso de compilación en `.github/workflows/release.yml` y la sección Acceptance Pipeline de `shared-articles/engineering.prompt`.

## Forma del trofeo en `behavior-tests` (los dos equipos)

La skill compartida `behavior-tests` ahora ordena el testeo como el Testing Trophy: chequeos estáticos primero (tipos, linter, warnings), integración como la mayor parte, unit solo donde paga y pocos end to end para el recorrido principal. Ya aplica a los dos equipos; el reviewer del equipo de 2 además corre los chequeos estáticos antes de la suite.

## Tests por riesgo, no por cantidad (2026-12-24)

En el equipo de 2 ya no hay un test por cada ejemplo y edge case. Se ordenan por riesgo: los caros de romper tienen test propio, el resto comparte test o se prueba con un chequeo estático o una ejecución real. Hay un tope orientativo de unas 10 funciones de test por feature de unas 400 líneas, el reviewer solo agrega tests de alto riesgo que falten y poda los que sobran, y no se corre cobertura.

Las skills `behavior-tests` y `critical-properties` y el subagente `coder` son compartidos, así que ya llegan al equipo de 4. Falta en sus prompts:

1. `template/swarmforge/roles/coder.prompt`: quitar "one for every acceptance example and edge case" y el test de regresión obligatorio por cada defecto.
2. `template/swarmforge/roles/reviewer.prompt`: quitar la cobertura y "Write every test that is missing".
3. `template/swarmforge/constitution/articles/project.prompt`: copiar la sección Tests Prove Behavior del dúo.

## Pendiente para los dos equipos

- Cuando las librerías de property testing estén probadas en proyectos reales, decidir si pasan a ser dependencias obligatorias del swarm (como engram y herdr, en `swarm_python/deps.py`).
- La skill `critical-properties` ya nombra librería de propiedades y herramienta de mutación para Python, TypeScript/JavaScript (incluido Angular), Rust, C#/.NET, Go, Java/Kotlin, Clojure y Elixir, con un plan B manual para lenguajes sin herramientas. Si se agrega un lenguaje que se use seguido, sumarlo ahí.
