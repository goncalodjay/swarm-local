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

export class DetachKeyFilter {
  private pending = false;

  /**
   * Feed raw stdin text, get back what to forward to the attach client.
   * `ctrl+k q` becomes herdr's detach sequence; `ctrl+k ctrl+k` sends one
   * literal ctrl+k to the agent; `ctrl+k <other>` forwards both keys.
   * A trailing lone `ctrl+k` is held until the next chunk.
   */
  feed(input: string): string {
    let out = "";
    for (const ch of input) {
      if (!this.pending) {
        if (ch === DETACH_PREFIX) this.pending = true;
        else out += ch;
        continue;
      }
      this.pending = false;
      if (ch === DETACH_KEY) out += HERDR_DETACH_SEQUENCE;
      else if (ch === DETACH_PREFIX) out += DETACH_PREFIX;
      else out += DETACH_PREFIX + ch;
    }
    return out;
  }
}
