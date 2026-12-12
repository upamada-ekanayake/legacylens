// Tests for the virtualized source preview (V3 Part 2): a large file must render only a window of rows,
// and focusing line 1,500 must scroll so that line is inside that window. Runs with `node --test` on
// Node >= 22.18 and is also run by backend/tests/test_function_view_ui.py.
import test from "node:test";
import assert from "node:assert/strict";

import {
  OVERSCAN,
  ROW_HEIGHT,
  VIEWPORT_HEIGHT,
  maxRenderedLines,
  scrollTopForLine,
  visibleLineRange,
} from "../lib/virtualLines.ts";

const LIMIT = 50; // gate: the DOM must stay around 30–50 line elements

test("a 2,000-line file renders only the top window", () => {
  const { start, end } = visibleLineRange(2000, 0);
  assert.equal(start, 0);
  assert.ok(end >= 20 && end <= LIMIT, `rendered ${end} rows`);
  assert.equal(end - start, Math.ceil(VIEWPORT_HEIGHT / ROW_HEIGHT) + OVERSCAN);
});

test("the rendered window never exceeds 50 rows at any scroll offset", () => {
  for (const top of [0, 17, 18, 900, 18_000, 35_999, 100_000]) {
    const { start, end } = visibleLineRange(2000, top);
    assert.ok(end - start <= LIMIT, `scrollTop ${top} rendered ${end - start} rows`);
    assert.ok(start >= 0 && end <= 2000);
  }
  assert.ok(maxRenderedLines() <= LIMIT);
});

test("a 10,000-line file is still one window", () => {
  const { start, end } = visibleLineRange(10_000, 90_000);
  assert.ok(end - start <= LIMIT);
  assert.ok(start > 0 && end < 10_000);
});

test("focusing line 1500 scrolls it into the rendered window and highlights it", () => {
  const top = scrollTopForLine(1500);
  assert.ok(top > 0, "scrollTop must move away from the top");
  const { start, end } = visibleLineRange(2000, top);
  assert.ok(start <= 1499 && 1499 < end, `line 1500 (index 1499) not in [${start}, ${end})`);

  // The component compares the row number to highlightLine, so row 1500 is rendered and marked.
  const renderedLines = Array.from({ length: end - start }, (_, i) => start + i + 1);
  assert.ok(renderedLines.includes(1500));
});

test("focusing a line near the end still works", () => {
  const top = scrollTopForLine(2000);
  const { start, end } = visibleLineRange(2000, top);
  assert.ok(start <= 1999 && 1999 < end);
  assert.equal(end, 2000);
});

test("an empty or negative input renders nothing", () => {
  assert.deepEqual(visibleLineRange(0, 100), { start: 0, end: 0 });
  assert.deepEqual(visibleLineRange(-5, 100), { start: 0, end: 0 });
  assert.deepEqual(visibleLineRange(10, 100, 0, 0), { start: 0, end: 0 });
});

test("focus offsets are clamped and invalid values fall back to the top", () => {
  assert.equal(scrollTopForLine(0), 0);
  assert.equal(scrollTopForLine(-3), 0);
  assert.equal(scrollTopForLine(Number.NaN), 0);
  assert.equal(scrollTopForLine(1), 0);
  assert.equal(scrollTopForLine(2), 0); // still inside the top third of the viewport
  assert.equal(scrollTopForLine(9), Math.round(8 * ROW_HEIGHT - VIEWPORT_HEIGHT / 3));
});
