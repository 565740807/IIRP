import { Fragment, createContext, useContext, type ButtonHTMLAttributes, type ComponentType, type ReactNode } from "react";
import type { Analysis, Basis, Candle, Period } from "./analysis";
import type { EventAnalysis } from "./events";
import { useGuestSources } from "./access";

export type ResultAnalysis = Analysis | EventAnalysis;
/**
 * A header contribution renders ``StatTile`` elements in the row of key figures;
 * ``period`` is the key of the period on display (seasonal results only).
 */
export type ResultHeaderProps = {
  symbol: string; basis?: Basis; period?: string; onLocate?: (id: string) => void;
};

export type ResultEntry = { symbol: string; period: Period; candle: Candle };
/** What an installed feature does with a year of the details: opens it, beside others or alone. */
export type ResultRow = {
  active: boolean;
  /** The year in words, for a screen reader. */
  name: string;
  toggle: (event: { ctrlKey: boolean; metaKey: boolean }) => void;
};
export type ResultTools = {
  cell?: (entry: ResultEntry) => ButtonHTMLAttributes<HTMLButtonElement> | undefined;
  row?: (entry: ResultEntry) => ResultRow | undefined;
  /** A period's column header (the monthly grid's month buttons). */
  column?: (entry: Omit<ResultEntry, "candle">) =>
    ButtonHTMLAttributes<HTMLButtonElement> | undefined;
  header?: ComponentType<ResultHeaderProps>;
  controls?: ReactNode;
  panel?: ReactNode;
  /** Full width below the monthly grid and its side card. */
  wide?: ReactNode;
};
export type ResultExtension = ComponentType<{ analysis: ResultAnalysis; children: ReactNode }>;
const Tools = createContext<readonly ResultTools[]>([]);

/** Compose optional contributions; an empty registry leaves the result unchanged. */
export function ResultExtensions({ sources, analysis, children }: { sources: readonly ResultExtension[]; analysis: ResultAnalysis; children: ReactNode }) {
  return useGuestSources(sources).reduceRight((child, Source, index) => <Source key={index} analysis={analysis}>{child}</Source>, children);
}
export function ResultContribution({ value, children }: { value: ResultTools; children: ReactNode }) {
  const previous = useContext(Tools);
  return <Tools.Provider value={[...previous, value]}>{children}</Tools.Provider>;
}
export function useResultTools() { return useContext(Tools); }
export function ResultSlot({ name, symbol = "", ...header }: Omit<ResultHeaderProps, "symbol"> & {
  symbol?: string; name: "header" | "controls" | "panel" | "wide";
}) {
  return useResultTools().map((tool, index) => {
    if (name === "header") {
      const Header = tool.header;
      return Header ? <Header key={index} symbol={symbol} {...header} /> : null;
    }
    return <Fragment key={index}>{tool[name]}</Fragment>;
  });
}
