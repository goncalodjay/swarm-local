import { describe, test } from "node:test";
import assert from "node:assert/strict";
import { detachHint, NESTED_HERDR_HINT, nestedHerdrBlocked, parseLastExit, parseLifecycles, parseTerminalId, planAttach } from "../src/io.ts";

const refused = () => "error: nested herdr is disabled by default.\nsee configuration if you want to enable it.";
const noTerminal = () => "herdr: cannot attach without a usable terminal";

test("outside herdr the attach is never probed", () => {
  let probed = false;
  const result = nestedHerdrBlocked("s", {}, () => {
    probed = true;
    return refused();
  });
  assert.equal(result, null);
  assert.equal(probed, false);
});

test("inside herdr a refused nested client yields the allow_nested hint", () => {
  assert.equal(nestedHerdrBlocked("s", { HERDR_ENV: "1" }, refused), NESTED_HERDR_HINT);
});

test("inside herdr with nesting allowed the attach proceeds", () => {
  assert.equal(nestedHerdrBlocked("s", { HERDR_ENV: "1" }, noTerminal), null);
});

test("the agent log yields the most recent exit", () => {
  const text =
    "2026-12-20T20:58:42-0300 agent-exit role=specifier exit_code=0\n" +
    "2026-12-20T20:59:25-0300 agent-exit role=specifier exit_code=1\n";
  assert.deepEqual(parseLastExit(text), { code: 1, at: "2026-12-20T20:59:25-0300" });
  assert.equal(parseLastExit(""), null);
});

test("agents.json statuses map to lifecycles", () => {
  const text = JSON.stringify({
    specifier: { status: "running", task: "login" },
    coder: { status: "parked" },
    reviewer: { status: "wanted" },
    architect: { status: "failed" },
    extra: { status: "bogus" },
  });
  assert.deepEqual(parseLifecycles(text), {
    specifier: "running",
    coder: "parked",
    reviewer: "starting",
    architect: "failed",
  });
});

test("unreadable agents.json means no lifecycle information", () => {
  assert.deepEqual(parseLifecycles("{half"), {});
  assert.deepEqual(parseLifecycles("null"), {});
});

describe("planAttach", () => {
  const target = { workspaceId: "w2", paneId: "w2:p1" };
  const resolves = (_s: string, pane: string) => (pane === "w2:p1" ? "term_abc" : null);

  test("opens only the role's terminal on macOS and Linux", () => {
    for (const platform of ["darwin", "linux"] as const) {
      const plan = planAttach(platform, "swarmforge-x", target, resolves);
      assert.equal(plan.mode, "terminal");
      assert.deepEqual(plan.args, ["--session", "swarmforge-x", "terminal", "attach", "term_abc", "--takeover"]);
    }
  });

  test("falls back to the full client on Windows, which has no direct attach", () => {
    let asked = false;
    const plan = planAttach("win32", "swarmforge-x", target, () => { asked = true; return "term_abc"; });
    assert.equal(plan.mode, "workspace");
    assert.deepEqual(plan.args, ["--session", "swarmforge-x"]);
    assert.equal(asked, false);
  });

  test("falls back to the full client when the terminal cannot be resolved", () => {
    assert.equal(planAttach("darwin", "s", { workspaceId: "w9", paneId: "w9:p1" }, resolves).mode, "workspace");
    assert.equal(planAttach("darwin", "s", { workspaceId: "w2", paneId: "" }, resolves).mode, "workspace");
  });
});

describe("parseTerminalId", () => {
  test("reads the terminal id from herdr pane get", () => {
    const out = JSON.stringify({ result: { pane: { pane_id: "w2:p1", terminal_id: "term_661809bfb63782" } } });
    assert.equal(parseTerminalId(out), "term_661809bfb63782");
  });

  test("returns null for errors and junk", () => {
    assert.equal(parseTerminalId(""), null);
    assert.equal(parseTerminalId("not json"), null);
    assert.equal(parseTerminalId(JSON.stringify({ error: { code: "pane_not_found" } })), null);
  });
});

test("detachHint names ctrl+k q except on Windows", () => {
  assert.equal(detachHint("darwin"), "Ctrl+k q back");
  assert.equal(detachHint("win32"), "");
});
