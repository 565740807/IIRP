import {
  Fragment, createContext, useContext, useMemo, type ComponentType, type ReactNode,
} from "react";
import { useGuestSources } from "./access";
/**
 * The page a feature adds to: a person, a company, or a market instrument's page
 * (``/market/:symbol``), whose ``id`` is the instrument's code (^GSPC, QQQ).
 */
export type EntityIdentity = {
  kind: "person" | "company" | "market"; id: string; name: string;
  /** A company's code: undefined while it is read, null when it has none or could not be read. */
  ticker?: string | null;
  ready: boolean;
  /** A market instrument's daily bars: ``long`` from the local long-term prices, else a fetch
   * or cache (null until read). A feature that reads long-term prices asks only for ``long``. */
  daily?: "long" | "history" | "cache" | "quote" | null;
};
/**
 * More of a stock's or an instrument's page, in its address as ``?tab=<key>``: a topic beside the
 * chart (``place: "side"``: blocks of the topics' panel, each a Card with ``plain``) or a view as
 * wide as the page (the default), or a page of the feature's own (``to``). ``order`` places a
 * topic among the page's own (overview 0, insiders 10) and a view among the ways to full pages.
 * What a topic draws on the chart it gives with ``useChartDrawing`` (lib/entityChart).
 */
export type EntityTab = { key: string; label: ReactNode; order?: number } & (
  { to: string; view?: never; place?: never }
  | { view: ReactNode; place?: "side" | "page"; to?: never });
/**
 * A block of the overview, the first topic beside the chart, in ``order``. ``takes``: the
 * overview's own blocks (``OVERVIEW_BLOCKS``) the card shows within itself, which are then not
 * drawn on their own (the coming events' card shows the next earnings as its first line).
 */
export type OverviewCard = {
  id: string; order: number; node: ReactNode; takes?: readonly string[];
};
export type ChartPoint = { date: string; price: number };
/**
 * A dated mark in the track under the chart's candles, told apart by its shape and
 * hover line; its ink is a status color (--ok, --warn or --neutral-mark), never up or down.
 */
export type LayerPoint = {
  /** The session it is drawn on, as the feature decides; any other day is not drawn. */
  date: string;
  shape: "square" | "diamond" | "dot";
  tone: "ok" | "warn" | "neutral";
  /** One line of the day's hover text. */
  label: string;
  /** The feature's own reference, handed back on a click. */
  key?: string;
};
/**
 * Drawing over the page's daily chart, in dates and prices: line segments,
 * horizontal levels and shaded stretches, in the up, down or neutral ink; and dated
 * points in a track under the candles, which shows only while it has one.
 */
export type ChartLayer = {
  id: string;
  label?: string;
  tone?: "up" | "down" | "neutral";
  segments?: readonly { start: ChartPoint; end: ChartPoint }[];
  levels?: readonly { price: number; label?: string }[];
  areas?: readonly { start: string; end: string }[];
  points?: readonly LayerPoint[];
  /** A click on a mark in the track: the day and this layer's points of it. */
  onPoint?: (date: string, points: readonly LayerPoint[]) => void;
};
export type EntityTools = {
  actions?: ReactNode;
  sections?: ReactNode;
  tabs?: readonly EntityTab[];
  overview?: readonly OverviewCard[];
  chartLayers?: readonly ChartLayer[];
  /** One short line under the chart, after its legend. */
  chartNote?: ReactNode;
};
export type EntityExtension = ComponentType<{ entity: EntityIdentity; children: ReactNode }>;
const Tools = createContext<readonly EntityTools[]>([]);
export function EntityExtensions({ sources, entity, children }: { sources: readonly EntityExtension[]; entity: EntityIdentity; children: ReactNode }) {
  return useGuestSources(sources).reduceRight((child, Source, index) => <Source key={index} entity={entity}>{child}</Source>, children);
}
export function EntityContribution({ value, children }: { value: EntityTools; children: ReactNode }) {
  const previous = useContext(Tools);
  const tools = useMemo(() => [...previous, value], [previous, value]);
  return <Tools.Provider value={tools}>{children}</Tools.Provider>;
}
export function EntitySlot({ name }: { name: "actions" | "sections" }) {
  return useContext(Tools).map((tool, index) => <Fragment key={index}>{tool[name]}</Fragment>);
}
// The names of the page's own topics, views and studies.
const OWN_TABS = ["overview", "insider", "market", "monthly", "interval", "earnings"];
/** The features' tabs in order; a key taken twice, or by the page itself, fails visibly. */
export function entityTabs(tools: readonly EntityTools[]) {
  const tabs = tools.flatMap((tool) => tool.tabs ?? []);
  const seen = new Set(OWN_TABS);
  for (const { key } of tabs) {
    if (seen.has(key)) throw new Error(`extensions.registration_conflict:tab:${key}`);
    seen.add(key);
  }
  return tabs.sort((a, b) => (a.order ?? 50) - (b.order ?? 50));
}
export function useEntityTabs(): EntityTab[] {
  const tools = useContext(Tools);
  return useMemo(() => entityTabs(tools), [tools]);
}
// The overview's own blocks; a card may not take one of their anchors.
export const OVERVIEW_BLOCKS = ["chart", "insider-summary", "earnings", "month", "facts", "insider",
  "heat"];
/** The features' cards in order; an id taken twice, or by an own block, fails visibly. */
export function overviewCards(tools: readonly EntityTools[]) {
  const cards = tools.flatMap((tool) => tool.overview ?? []);
  const seen = new Set(OVERVIEW_BLOCKS);
  for (const card of cards) {
    if (seen.has(card.id)) throw new Error(`extensions.registration_conflict:overview:${card.id}`);
    seen.add(card.id);
  }
  return cards.sort((a, b) => a.order - b.order);
}
export function useOverviewCards(): OverviewCard[] {
  const tools = useContext(Tools);
  return useMemo(() => overviewCards(tools), [tools]);
}
/** The overview's own blocks a feature's card shows in their place (``OverviewCard.takes``). */
export function useTakenBlocks(): ReadonlySet<string> {
  const tools = useContext(Tools);
  return useMemo(() => new Set(tools.flatMap((tool) =>
    (tool.overview ?? []).flatMap((card) => card.takes ?? []))), [tools]);
}
export function useChartLayers(): ChartLayer[] {
  const tools = useContext(Tools);
  return useMemo(() => tools.flatMap((tool) => tool.chartLayers ?? []), [tools]);
}
export function useChartNotes(): ReactNode[] {
  const tools = useContext(Tools);
  return useMemo(() => tools.flatMap((tool) => tool.chartNote ? [tool.chartNote] : []), [tools]);
}
