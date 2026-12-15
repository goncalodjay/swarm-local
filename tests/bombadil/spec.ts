// Reglas para la TUI de swarm-kura. Los datos esperados son los que crea run.sh.
import { always, eventually } from "@antithesishq/bombadil";
import { CharSet } from "@antithesishq/bombadil/actions";
import { extract } from "@antithesishq/bombadil/terminal";
import { typeFromSet } from "@antithesishq/bombadil/terminal/defaults/actions";

export {
  exitSuccess,
  noReplacementChars,
} from "@antithesishq/bombadil/terminal/defaults/properties";

const screen = extract((state) =>
  Array.from({ length: state.grid.size.rows }, (_, i) => state.grid.rowText(i)).join("\n"),
);
const exited = extract((state) => state.exitStatus !== null);

const has = (text: string) => screen.current.includes(text);

// El detalle de un rol está a la vista (sin la ayuda encima).
const detailOf = (role: string) => has(`Detail — ${role}`) && !has("Focus: ");

// --- Abre correctamente ------------------------------------------------------
export const opensDashboard = eventually(
  () => has("Detail — specifier") && has("herdr: 2/4 matched"),
).within(10, "seconds");

export const neverUnavailable = always(() => !has("Swarm unavailable"));
export const staysOpen = always(() => !exited.current);

// --- Muestra la información correcta -----------------------------------------
export const specifierInfo = always(
  () => !detailOf("specifier") || has("State: waiting for reply"),
);
export const coderInfo = always(
  () => !detailOf("coder") || (has("Task: login-form") && has("State: working")),
);
export const reviewerInfo = always(
  () => !detailOf("reviewer") || has("Agent: parked"),
);
export const architectInfo = always(
  () => !detailOf("architect") || has("Agent: failed"),
);

// --- Teclas que prueba (sin `q`, que cierra la TUI) --------------------------
export const keys = typeFromSet(
  CharSet.fromLiterals(
    "\u001b[A", "\u001b[B", "\u001b[C", "\u001b[D", // flechas
    "j", "k", "g", "G", "h", "?",
    "\t", "\r", "\u001b", "\u000b", // Tab, Enter, Esc, Ctrl+k
  ),
);
