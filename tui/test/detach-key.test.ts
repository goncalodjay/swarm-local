import { test } from "node:test";
import assert from "node:assert/strict";
import { DetachKeyFilter, HERDR_DETACH_SEQUENCE } from "../src/detach-key.ts";

test("ctrl+k q becomes herdr's detach sequence", () => {
  assert.equal(new DetachKeyFilter().feed("\x0bq"), HERDR_DETACH_SEQUENCE);
});

test("plain input passes through untouched", () => {
  assert.equal(new DetachKeyFilter().feed("hello q \x1b[A"), "hello q \x1b[A");
});

test("q without the prefix is not a detach", () => {
  assert.equal(new DetachKeyFilter().feed("q"), "q");
});

test("ctrl+b q is not translated (herdr handles it itself)", () => {
  assert.equal(new DetachKeyFilter().feed("\x02q"), "\x02q");
});

test("ctrl+k ctrl+k sends one literal ctrl+k to the agent", () => {
  assert.equal(new DetachKeyFilter().feed("\x0b\x0b"), "\x0b");
});

test("ctrl+k followed by another key forwards both", () => {
  assert.equal(new DetachKeyFilter().feed("\x0bx"), "\x0bx");
});

test("the prefix is remembered across chunks", () => {
  const f = new DetachKeyFilter();
  assert.equal(f.feed("ab\x0b"), "ab");
  assert.equal(f.feed("q"), HERDR_DETACH_SEQUENCE);
  assert.equal(f.feed("q"), "q");
});

test("bytes of multi-byte UTF-8 characters are never mistaken for the prefix", () => {
  const bytes = Buffer.from("ñá€q", "utf8").toString("latin1");
  assert.equal(new DetachKeyFilter().feed(bytes), bytes);
});

test("kitty-protocol ctrl+k q is recognised", () => {
  assert.equal(new DetachKeyFilter().feed("\x1b[107;5uq"), HERDR_DETACH_SEQUENCE);
  assert.equal(new DetachKeyFilter().feed("\x1b[107;5u\x1b[113u"), HERDR_DETACH_SEQUENCE);
  assert.equal(new DetachKeyFilter().feed("\x1b[107;5:1u\x1b[113;1:1u"), HERDR_DETACH_SEQUENCE);
});

test("kitty ctrl+k with lock modifiers still counts", () => {
  // 69 = 1 + ctrl(4) + caps_lock(64)
  assert.equal(new DetachKeyFilter().feed("\x1b[107;69uq"), HERDR_DETACH_SEQUENCE);
});

test("kitty release events are swallowed", () => {
  assert.equal(new DetachKeyFilter().feed("\x1b[107;5:3u"), "");
  assert.equal(new DetachKeyFilter().feed("\x1b[107;5u\x1b[107;5:3uq"), HERDR_DETACH_SEQUENCE);
});

test("other kitty keys pass through", () => {
  assert.equal(new DetachKeyFilter().feed("\x1b[97u"), "\x1b[97u");
  assert.equal(new DetachKeyFilter().feed("\x1b[113;5u"), "\x1b[113;5u");
});
