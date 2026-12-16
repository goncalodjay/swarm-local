import { DetachKeyFilter } from "./detach-key.ts";
import { child } from "./logger.ts";

const log = child("attach-pty");

/** Whether this runtime can run a child on a PTY we own (Bun >= 1.3.5). */
export function ptyAttachSupported(): boolean {
  const bun = (globalThis as { Bun?: { spawn?: unknown } }).Bun;
  return typeof bun?.spawn === "function" && process.stdin.isTTY === true && process.stdout.isTTY === true;
}

/**
 * Run `herdr <args>` on a PTY and bridge it to our stdin/stdout, translating
 * the TUI's detach sequence (see detach-key.ts). Resolves with the child's
 * exit code. The caller owns terminal hand-off (renderer suspend/resume).
 */
export function attachViaPty(args: string[]): Promise<number | null> {
  return new Promise((resolve, reject) => {
    const Bun = (globalThis as unknown as { Bun: any }).Bun;
    const filter = new DetachKeyFilter();
    const cols = process.stdout.columns || 80;
    const rows = process.stdout.rows || 24;
    const wasRaw = process.stdin.isRaw === true;

    let proc: any;
    try {
      proc = Bun.spawn(["herdr", ...args], {
        terminal: {
          cols,
          rows,
          data(_terminal: unknown, chunk: Uint8Array) {
            process.stdout.write(chunk);
          },
        },
      });
    } catch (err) {
      reject(err);
      return;
    }

    let bytesIn = 0;
    const onData = (buf: Buffer): void => {
      const text = buf.toString("latin1");
      bytesIn += buf.length;
      // Never log what is typed into the agent; only the shortcut's own keys.
      if (text.includes("\x0b") || /\x1b\[107[;:]/.test(text)) {
        log.info({ event: "pty_detach_prefix_seen", hex: buf.toString("hex") }, "detach prefix key received");
      }
      const forward = filter.feed(text);
      if (forward !== "") proc.terminal?.write(Buffer.from(forward, "latin1"));
    };
    const onResize = (): void => {
      try {
        proc.terminal?.resize(process.stdout.columns || cols, process.stdout.rows || rows);
      } catch (err) {
        log.warn({ event: "pty_resize_failed", err }, "cannot resize attach pty");
      }
    };

    process.stdin.setRawMode(true);
    process.stdin.resume();
    process.stdin.on("data", onData);
    process.stdout.on("resize", onResize);

    log.info({ event: "pty_attach_start", cols, rows, wasRaw }, "attach on pty");
    proc.exited.then(
      (code: number | null) => {
        log.info({ event: "pty_attach_end", code, bytesIn }, "attach on pty ended");
        process.stdin.off("data", onData);
        process.stdout.off("resize", onResize);
        try {
          process.stdin.setRawMode(wasRaw);
          process.stdin.pause();
        } catch {
          // tty already gone
        }
        try {
          proc.terminal?.close();
        } catch {
          // already closed
        }
        resolve(code);
      },
      (err: unknown) => reject(err),
    );
  });
}
