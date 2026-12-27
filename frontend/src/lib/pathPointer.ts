import type { ECharts } from "echarts/core";

export type PointerPath = { id: string; values: (number | null)[] };

/** Stable ties use input order; absent observations never stand in for zero. */
export function nearestPath(paths: PointerPath[], index: number, y: number) {
  if (!Number.isFinite(y)) return null;
  let nearest: { id: string; distance: number } | null = null;
  for (const path of paths) {
    const value = path.values[index];
    if (value == null || !Number.isFinite(value)) continue;
    const distance = Math.abs(value - y);
    if (!nearest || distance < nearest.distance) nearest = { id: path.id, distance };
  }
  return nearest;
}

/** Resolve the pointer over the entire plot, including canvas background and touch taps. */
export function bindPathPointer(chart: ECharts, paths: PointerPath[], references: PointerPath[], count: number,
  onMove: (id: string | null, index: number, position: number[]) => void,
  onClick: (id: string | null) => void, onLeave: () => void) {
  const locate = (event: { offsetX: number; offsetY: number }) => {
    const position = [event.offsetX, event.offsetY];
    if (!chart.containPixel({ gridIndex: 0 }, position)) return null;
    const [x] = chart.convertFromPixel({ gridIndex: 0 }, position) as number[];
    const index = Math.max(0, Math.min(count - 1, Math.round(x)));
    const pixels = (items: PointerPath[]) => items.map(path => ({ id: path.id, values: path.values.map((value, i) =>
      i !== index || value == null ? null : (chart.convertToPixel({ gridIndex: 0 }, [index, value]) as number[])[1]) }));
    const eventHit = nearestPath(pixels(paths), index, position[1]);
    const referenceHit = nearestPath(pixels(references), index, position[1]);
    // Reference lines have their own names; only take precedence when actually near them.
    const hit = referenceHit && referenceHit.distance <= 6 && (!eventHit || referenceHit.distance < eventHit.distance) ? referenceHit : eventHit;
    return { hit, eventHit, index, position };
  };
  const move = (event: { offsetX: number; offsetY: number }) => {
    const located = locate(event);
    if (!located) { onLeave(); return; }
    onMove(located.hit?.id ?? null, located.index, located.position);
  };
  const click = (event: { offsetX: number; offsetY: number }) => {
    const located = locate(event);
    onClick(located?.eventHit && located.eventHit.distance <= 18 ? located.eventHit.id : null);
    move(event);
  };
  const zr = chart.getZr();
  zr.on("mousemove", move); zr.on("click", click); zr.on("globalout", onLeave);
  return () => { zr.off("mousemove", move); zr.off("click", click); zr.off("globalout", onLeave); };
}
