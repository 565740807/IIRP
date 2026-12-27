import { useTranslation } from "react-i18next";
import { TickerChips } from "@/components/events/EventPageParts";
import { groupings } from "@/components/events/eventColumns";
import type { EventStudy } from "@/components/events/eventStudy";
import { BasisChoice } from "@/components/analysis/References";
import { PageContents } from "@/components/ui/page-contents";

/** Stays in view while the blocks scroll by: which ticker, the parts of the page, the measure. */
export function EventBar({ study }: { study: EventStudy }) {
  const { t } = useTranslation();
  const { kind, analysis, results, result, benchmark, sector, basis, setBasis, onFocus } = study;
  const part = (id: string, label: string) => ({ id, label: t(label) });
  const parts = [
    part("e-summary", "ui.analysis.toc.summary"),
    part("e-path", "ui.analysis.toc.paths"),
    part("e-box", "ui.analysis.toc.windows"),
    part("e-candles", "ui.analysis.toc.candles"),
    ...(groupings(result, results).length ? [part("e-groups", "ui.analysis.toc.groups")] : []),
    ...(kind === "earnings" ? [part("e-daily", "ui.events.daily.title")] : []),
    part("e-events", "ui.analysis.toc.events"),
    ...(results.length > 1 ? [part("e-tickers", "ui.analysis.toc.tickers")] : []),
  ];
  return (
    <div className="space-y-1.5">
      <TickerChips analysis={analysis} focused={result.symbol} onFocus={onFocus} />
      {result.rows.length > 0 && <PageContents className="static mx-0 border-0 bg-transparent p-0 backdrop-blur-none" items={parts}
        actions={<BasisChoice value={basis} onChange={setBasis} benchmark={!!benchmark} sector={!!sector} />} />}
    </div>
  );
}
