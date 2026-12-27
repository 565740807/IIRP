import { escapeHtml } from "@/lib/chartTooltip";
import type { ChartInks } from "@/lib/colors";
import type { ChartLayer, ChartPoint, LayerPoint } from "@/lib/entityExtensions";

export type LayerInk = { up: string; down: string; neutral: string };
/** A level's label as drawn: its text and ink, or ``null`` when another level's line carries it. */
export type LevelLabel = { text: string; color: string } | null;

/**
 * The drawn label of each level, layer by layer. Labels sit above their lines, so
 * levels closer than ``row`` pixels apart would print over each other: such a run
 * shares one line on its highest level ("A · B", top first) and the others show
 * none; their lines stay. ``y`` gives a price's pixel height, smaller being higher.
 * A shared line takes its levels' ink when they agree and the neutral ink otherwise.
 */
export function levelLabels(layers: readonly ChartLayer[], y: (price: number) => number,
  row: number, ink: LayerInk): LevelLabel[][] {
  const labels: LevelLabel[][] = layers.map((layer) => (layer.levels ?? []).map(() => null));
  const shown = layers.flatMap((layer, at) => (layer.levels ?? []).map((level, index) => ({
    at, index, text: level.label ?? "", color: ink[layer.tone ?? "neutral"], y: y(level.price),
  }))).filter((level) => level.text);
  if (shown.some((level) => !Number.isFinite(level.y))) {
    for (const level of shown) labels[level.at][level.index] = { text: level.text, color: level.color };
    return labels;
  }
  shown.sort((a, b) => a.y - b.y);
  let run: typeof shown = [];
  const close = () => {
    if (!run.length) return;
    const colors = new Set(run.map((level) => level.color));
    labels[run[0].at][run[0].index] = {
      text: run.map((level) => level.text).join(" · "),
      color: colors.size === 1 ? run[0].color : ink.neutral,
    };
    run = [];
  };
  for (const level of shown) {
    if (run.length && level.y - run.at(-1)!.y >= row) close();
    run.push(level);
  }
  close();
  return labels;
}

/**
 * ECharts series drawing optional features' layers over a daily chart of ``dates``
 * (sessions, oldest first): segments and levels as mark lines, stretches as mark
 * areas. A day off the sessions sits on the next one; a segment or stretch with a
 * day before the first session or after the last is left out. Each level shows its
 * own label unless ``labels`` (from ``levelLabels``) says how to draw them.
 */
export function layerSeries(layers: readonly ChartLayer[], dates: readonly string[],
  ink: LayerInk, font: number, labels?: readonly LevelLabel[][], surface?: string) {
  const first = dates[0];
  const last = dates.at(-1);
  const place = (day: string) => (first && last && day >= first && day <= last
    ? dates.find((value) => value >= day) : undefined);
  const at = (point: ChartPoint) => [place(point.date), point.price];
  return layers.map((layer, position) => {
    const color = ink[layer.tone ?? "neutral"];
    const segments = (layer.segments ?? [])
      .filter((line) => place(line.start.date) && place(line.end.date))
      .map((line) => [{ coord: at(line.start) }, { coord: at(line.end) }]);
    const levels = (layer.levels ?? []).map((level, index) => {
      const drawn = labels?.[position]?.[index];
      return {
        yAxis: level.price, name: level.label ?? "", lineStyle: { type: "dashed" as const },
        label: !labels ? { formatter: "{b}" }
          : drawn ? { show: true, formatter: () => drawn.text, color: drawn.color } : { show: false },
      };
    });
    const areas = (layer.areas ?? []).filter((area) => place(area.start) && place(area.end))
      .map((area) => [{ xAxis: place(area.start) }, { xAxis: place(area.end) }]);
    return {
      type: "scatter" as const,
      id: `layer:${layer.id}`,
      name: layer.id,
      silent: true,
      data: [],
      markLine: {
        animation: false,
        silent: true,
        symbol: "none",
        // Over the trade marks (z 5): a price under one could not be read.
        z: 6,
        lineStyle: { color, width: 1.5 },
        label: { color, fontSize: font, position: "insideEndTop" as const, backgroundColor: surface, padding: [0, 2] },
        data: [...segments, ...levels],
      },
      markArea: { itemStyle: { color, opacity: 0.08 }, data: areas },
    };
  });
}

// Top to bottom in the track, with the symbol and hover glyph of each shape.
export const POINT_SHAPES = {
  square: { row: 0.8, symbol: "rect", size: 8, glyph: "■" },
  diamond: { row: 0.5, symbol: "diamond", size: 10, glyph: "◆" },
  dot: { row: 0.2, symbol: "circle", size: 7, glyph: "●" },
} as const;

/** A drawn mark in the track: one per day and shape, carrying the points it stands for. */
export type TrackMark = {
  date: string;
  shape: LayerPoint["shape"];
  tone: LayerPoint["tone"];
  points: { layer: number; point: LayerPoint }[];
};

/**
 * The marks of the track under the candles of ``dates`` (sessions, oldest first), by
 * day and then shape (square, diamond, dot). A point is drawn on its own day only:
 * one that is not among the sessions is left out, never moved to another session, as
 * the feature decides which session it counts on. Points of one day and shape, from
 * any layer, share one mark in the first one's ink. No point drawn, no track.
 */
export function trackMarks(layers: readonly ChartLayer[], dates: readonly string[]): TrackMark[] {
  const sessions = new Set(dates);
  const marks = new Map<string, TrackMark>();
  layers.forEach((layer, at) => {
    for (const point of layer.points ?? []) {
      if (!sessions.has(point.date)) continue;
      const id = `${point.date}:${point.shape}`;
      const mark = marks.get(id) ?? { date: point.date, shape: point.shape, tone: point.tone, points: [] };
      mark.points.push({ layer: at, point });
      marks.set(id, mark);
    }
  });
  const order = Object.keys(POINT_SHAPES);
  return [...marks.values()].sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1
    : order.indexOf(a.shape) - order.indexOf(b.shape)));
}

/** Every point of one day in the track, square first, as (layer, point). */
export function dayPoints(marks: readonly TrackMark[], date: string) {
  return marks.filter((mark) => mark.date === date).flatMap((mark) => mark.points);
}

/** A day's hover text: its heading, then each point's shape in its ink and its label. */
export function pointsText(heading: string, points: readonly { point: LayerPoint }[],
  inks: Pick<ChartInks, "ok" | "warn" | "neutral">) {
  const line = ({ point }: { point: LayerPoint }) => `<span style="display:block;max-width:22rem;`
    + `overflow:hidden;text-overflow:ellipsis;white-space:nowrap"><span style="color:`
    + `${inks[point.tone]}">${POINT_SHAPES[point.shape].glyph}</span> ${escapeHtml(point.label)}</span>`;
  return `${escapeHtml(heading)}${points.map(line).join("")}`;
}
