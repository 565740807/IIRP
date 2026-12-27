import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Download } from "lucide-react";
import { pct } from "@/lib/analysis";
import type { ChartHandle } from "@/lib/useChart";
import type { EventStudy } from "@/components/events/eventStudy";
import { referenceItems } from "@/components/events/PathCard";
import { ReactionCandles } from "@/components/events/ReactionCandles";
import { ChartSpace } from "@/components/layout/chart-space";
import { Card } from "@/components/ui/card";
import { toggled } from "@/components/ui/chart-frame";
import { ChartLegend } from "@/components/ui/chart-legend";
import { IconButton } from "@/components/ui/icon-button";

/** Every event's first session able to react, as one candle each. */
export function FirstSessionCard({ study }: { study: EventStudy }) {
  const { t } = useTranslation();
  const chart = useRef<ChartHandle>(null);
  const [off, setOff] = useState<string[]>([]);
  const { result, benchmark, selected, select } = study;
  const { reaction } = result.summary;
  const title = t("ui.events.first.title", { ticker: result.symbol });
  const references = referenceItems(study);
  return (
    <Card id="e-candles" title={title} note={reaction?.n
        ? t("ui.chart.events", { up: reaction.up, count: reaction.n, median: pct(reaction.median, 2) }) : null}
      info={`${t("ui.events.candles_legend")} ${t("ui.events.daily.legacy")}`}
      actions={<IconButton label={t("ui.events.save_picture")} onClick={() => chart.current?.save()}><Download /></IconButton>}>
      {references.length > 0 && <ChartLegend items={references} hidden={off} onToggle={(key) => setOff(toggled(off, key))} />}
      <ChartSpace className="mt-1">
        <ReactionCandles ref={chart} selected={selected} onSelect={select} result={result} title={title}
          benchmark={off.includes("benchmark") ? null : benchmark} showSector={!off.includes("sector")} />
      </ChartSpace>
    </Card>
  );
}
