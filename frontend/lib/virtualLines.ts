/**
 * Row-window math for the virtualized source preview (V3 Part 2).
 *
 * The preview renders a fixed 18px row, so the visible slice of a 5,000-line file is a pure function
 * of the scroll offset. Keeping it here (instead of inside the component) lets Node tests prove that a
 * 2,000-line file renders ~35 rows, not 2,000.
 */

/** Row height in pixels; must match the `leading-[18px]` class in SourcePreview. */
export const ROW_HEIGHT = 18;
/** Visible height in pixels; must match the `max-h-80` class in SourcePreview. */
export const VIEWPORT_HEIGHT = 320;
export const OVERSCAN = 8;

export interface LineWindow {
  /** First rendered line index (0-based). */
  start: number;
  /** One past the last rendered line index (0-based, exclusive). */
  end: number;
}

/** The slice of `count` rows to render for this scroll offset, with overscan on both sides. */
export function visibleLineRange(
  count: number,
  scrollTop: number,
  viewportHeight: number = VIEWPORT_HEIGHT,
  rowHeight: number = ROW_HEIGHT,
  overscan: number = OVERSCAN,
): LineWindow {
  if (count <= 0 || rowHeight <= 0) return { start: 0, end: 0 };
  const first = Math.floor(Math.max(0, scrollTop) / rowHeight);
  const visible = Math.ceil(Math.max(0, viewportHeight) / rowHeight);
  const start = Math.max(0, Math.min(count, first - overscan));
  const end = Math.max(start, Math.min(count, first + visible + overscan));
  return { start, end };
}

/** Scroll offset that puts 1-based `line` about one third from the top of the viewport. */
export function scrollTopForLine(
  line: number,
  viewportHeight: number = VIEWPORT_HEIGHT,
  rowHeight: number = ROW_HEIGHT,
): number {
  if (!Number.isFinite(line) || line < 1) return 0;
  return Math.max(0, Math.round((Math.floor(line) - 1) * rowHeight - viewportHeight / 3));
}

/** Upper bound on rendered rows for a viewport; the DOM never grows past this. */
export function maxRenderedLines(
  viewportHeight: number = VIEWPORT_HEIGHT,
  rowHeight: number = ROW_HEIGHT,
  overscan: number = OVERSCAN,
): number {
  return Math.ceil(Math.max(0, viewportHeight) / rowHeight) + 2 * overscan + 1;
}
