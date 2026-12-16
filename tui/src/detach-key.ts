/**
 * Detach shortcut for an attached agent terminal.
 *
 * `herdr terminal attach` hardcodes `ctrl+b q` as its detach sequence and
 * ignores `keys.prefix`/`keys.detach` from config.toml. When the TUI itself
 * runs inside herdr, the outer herdr claims that same `ctrl+b` prefix first,
 * so `ctrl+b q` quits the outer herdr instead of leaving the agent view.
 *
 * The TUI therefore sits between the keyboard and the attach client and
 * translates its own sequence (`ctrl+k q`, the same prefix as the TUI menu)
 * into the one herdr understands. Everything else passes through untouched.
 */
export const DETACH_PREFIX = "\x0b"; // ctrl+k
export const DETACH_KEY = "q";
/** What the herdr attach client treats as "detach": ctrl+b q. */
export const HERDR_DETACH_SEQUENCE = "\x02q";

/** A key press decoded from either legacy bytes or the kitty protocol (CSI u). */
interface Decoded {
  len: number;
  ctrlK: boolean;
  q: boolean;
  /** A key-release event (kitty event type 3): swallowed, never acted on. */
  release: boolean;
}

// CSI <code>[:alt] ; <mods>[:event] u   (kitty keyboard protocol)
const CSI_U = /^\x1b\[(\d+)(?::\d*)*(?:;(\d+)(?::(\d+))?)?(?:;[\d:]*)?u/;

function decodeAt(input: string, i: number): Decoded {
  const ch = input[i];
  if (ch === DETACH_PREFIX) return { len: 1, ctrlK: true, q: false, release: false };
  if (ch === "\x1b" && input[i + 1] === "[") {
    const m = CSI_U.exec(input.slice(i, i + 40));
    if (m) {
      const code = Number(m[1]);
      const mods = m[2] === undefined ? 0 : Number(m[2]) - 1;
      const release = m[3] === "3";
      const ctrl = (mods & 4) !== 0;
      const alt = (mods & 2) !== 0;
      return {
        len: m[0].length,
        ctrlK: code === 107 && ctrl && !alt,
        q: code === 113 && !ctrl && !alt,
        release,
      };
    }
  }
  return { len: 1, ctrlK: false, q: ch === DETACH_KEY, release: false };
}

export class DetachKeyFilter {
  private pending = false;

  /**
   * Feed raw stdin text, get back what to forward to the attach client.
   * `ctrl+k q` becomes herdr's detach sequence; `ctrl+k ctrl+k` sends one
   * literal ctrl+k to the agent; `ctrl+k <other>` forwards both keys.
   * A trailing lone `ctrl+k` is held until the next chunk. Both the legacy
   * byte (0x0b) and the kitty-protocol form (`ESC [ 107 ; 5 u`) count, since
   * a terminal that negotiated kitty keys sends the latter.
   */
  feed(input: string): string {
    let out = "";
    let i = 0;
    while (i < input.length) {
      const key = decodeAt(input, i);
      const raw = input.slice(i, i + key.len);
      i += key.len;
      if (key.release) {
        if (!key.ctrlK && !key.q) out += raw;
        continue;
      }
      if (!this.pending) {
        if (key.ctrlK) this.pending = true;
        else out += raw;
        continue;
      }
      this.pending = false;
      if (key.q) out += HERDR_DETACH_SEQUENCE;
      else if (key.ctrlK) out += DETACH_PREFIX;
      else out += DETACH_PREFIX + raw;
    }
    return out;
  }
}
