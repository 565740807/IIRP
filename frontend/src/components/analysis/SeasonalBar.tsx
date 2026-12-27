import { useTranslation } from "react-i18next";
import { BasisChoice } from "@/components/analysis/References";
import type { SeasonalStudy } from "@/components/analysis/seasonalStudy";
import { PageContents } from "@/components/ui/page-contents";

/** Stays in view while the blocks scroll by: the parts of the page and what they measure. */
export function SeasonalBar({ study }: { study: SeasonalStudy }) {
  const { t } = useTranslation();
  const { kind, benchmark, sectorSymbol, basis, setBasis } = study;
  const several = study.analysis.results.length > 1;
  const parts = kind === "monthly" ? ["summary", "months", "ranking", "heat", "candles", "box", "details"]
    : ["summary", "candles", ...(several ? ["ranking"] : []), "details",
      ...(several || benchmark || sectorSymbol ? ["box"] : [])];
  const labels: Record<string, string> = { candles: "years" };
  return (
    <PageContents className="static mx-0 border-0 bg-transparent p-0 backdrop-blur-none"
      items={parts.map((part) => ({ id: `a-${part}`, label: t(`ui.analysis.toc.${labels[part] ?? part}`) }))}
      actions={<BasisChoice value={basis} onChange={setBasis} benchmark={!!benchmark} sector={!!sectorSymbol} />} />
  );
}
