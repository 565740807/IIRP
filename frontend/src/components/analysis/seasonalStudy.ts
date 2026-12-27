import { useEffect, useState } from "react";
import type { Analysis, Basis, SeasonalKind, TickerResult } from "@/lib/analysis";
import { periodName } from "@/lib/analysis";

/**
 * What the parts of a monthly or interval result share: the ticker and period in focus, the
 * measure of the distributions, and the year a key figure leads to. The measure starts over with
 * another result. Null until a ticker has been computed.
 */
export function useSeasonalStudy({ kind, analysis, focused, month, setMonth }: {
  kind: SeasonalKind; analysis: Analysis | undefined; focused: string; month: number;
  setMonth: (month: number) => void;
}) {
  const [measure, setMeasure] = useState<{ id: string; basis: Basis } | null>(null);
  const [located, setLocated] = useState<{ id: string } | null>(null);
  const result: TickerResult | undefined = analysis?.results.find((item) => item.symbol === focused)
    ?? analysis?.results[0];
  const key = kind === "monthly" ? String(month) : "interval";
  const periodOf = (item: TickerResult) => item.data.periods.find((period) => period.key === key)!;
  const period = result && periodOf(result);
  useEffect(() => {
    // The year's line may come with another month: once that is drawn, it is found and shown.
    if (!located || located.id.split(":")[0] !== key) return;
    const target = document.querySelector<HTMLElement>(`[role=row] [data-result-entry="${CSS.escape(located.id)}"]`);
    if (!target) return;
    document.querySelectorAll("[data-result-target]").forEach((item) => item.removeAttribute("data-result-target"));
    target.setAttribute("data-result-target", located.id);
    const row = target.closest<HTMLElement>("[role=row]") ?? target;
    row.scrollIntoView({ block: "center", behavior: "instant" });
    row.animate([{ outline: "3px solid var(--primary)" }, { outline: "3px solid transparent" }], { duration: 2400 });
    target.focus({ preventScroll: true });
    setLocated(null);
  }, [located, key]);
  if (!analysis || !result || !period) return null;
  const { benchmark: pairing, sector, sector_comparison_included: sectorIncluded } = result.data.metadata;
  return {
    kind, analysis, result, period, periodOf, name: periodName(period),
    benchmark: (analysis.params.benchmark as string | null | undefined) ?? null,
    pairing, sector, sectorIncluded,
    /** The sector's fund, when the result compares with it. */
    sectorSymbol: sectorIncluded ? sector?.symbol ?? null : null,
    basis: measure?.id === analysis.id ? measure.basis : "absolute" as Basis,
    setBasis: (basis: Basis) => setMeasure({ id: analysis.id, basis }),
    /** Show a year ("3:2024") in the details, on its own month. */
    onLocate: (id: string) => {
      const target = Number(id.split(":")[0]);
      if (kind === "monthly" && target && target !== month) setMonth(target);
      setLocated({ id });
    },
  };
}
export type SeasonalStudy = NonNullable<ReturnType<typeof useSeasonalStudy>>;
