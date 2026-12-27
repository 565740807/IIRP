import type { ReactNode } from "react";
import { useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import type { Schemas } from "@/lib/api-client";
import { formatSignedRatio } from "@/lib/format";
import { sourceContext } from "@/lib/navigation";
import { useSectors } from "@/lib/sectorQueries";
import { useNdxSectors, useSectorIndex } from "@/lib/sectorStrip";
import { SignedBars, type SignedBar } from "@/components/ui/bars";
import { Card } from "@/components/ui/card";
import { ReadState } from "@/components/ui/read-state";
import { Segmented } from "@/components/ui/segmented";
import { Skeleton } from "@/components/ui/skeleton";
import { RefreshError } from "@/components/ui/states";
import { NdxDetails, TodayBasis } from "./SectorBasis";

type NdxItem = Schemas["NdxSectorItem"];
const SECTORS = 11;

/** The sector's whole name, its ETF, its place today and, for the Nasdaq-100, how it is estimated. */
function useTip(count: number) {
  const { t } = useTranslation();
  return (id: string, etf: string | null, rank: number | null | undefined, estimate?: NdxItem): ReactNode => <>
    {t(`ui.sectors.name.${id}`)}{etf && <> · {etf}</>}
    {rank != null && <> · {t("ui.sectors.strip_rank", { rank, count })}</>}
    {estimate && <NdxDetails item={estimate} />}
  </>;
}

/**
 * The eleven sectors' change today, the server's order and ranks, of the S&P 500 (by their ETFs)
 * or of the Nasdaq-100 (estimated from its members, read only when chosen); the choice is kept in
 * this browser and shared with the other pages that show sectors.
 */
export function SectorCard() {
  const { t } = useTranslation();
  const location = useLocation();
  const [index, setIndex] = useSectorIndex();
  const sp = useSectors({ enabled: index === "sp500" });
  const ndx = useNdxSectors(index === "ndx100");
  const tip = useTip(SECTORS);
  const link = { to: "/sectors", state: sourceContext(location) };
  const bar = (id: string, rank: number | null | undefined, value: string | null | undefined,
    more: ReactNode): SignedBar => ({
    key: id, name: t(`ui.sectors.short.${id}`), lead: rank, value, text: formatSignedRatio(value, 2),
    tip: more, ...link,
  });
  const read = index === "sp500" ? sp : ndx;
  const members = ndx.query.data;
  // A failed first read says so itself; this is for quotes or prices that could not be asked for.
  const late = read.query.data && !read.query.error ? read.error : null;
  const skeleton = Array.from({ length: SECTORS }, (_, row) => (
    <div key={row} className="flex h-6 items-center touch-input:h-control"><Skeleton className="h-3 w-full" /></div>
  ));
  const label = t(index === "sp500" ? "ui.sectors.strip_label" : "ui.sectors.ndx_label");
  const bars = (rows: SignedBar[]) => <SignedBars label={label} rows={rows} flash dense />;
  return (
    <Card id="sectors" title={t("ui.home.sectors.title")} more={{ ...link, label: t("ui.home.all") }}
      actions={<Segmented value={index} onValue={setIndex} label={t("ui.sectors.index_choice")} options={[
        { value: "sp500", label: t("ui.overview.index.sp500") },
        { value: "ndx100", label: t("ui.overview.index.nasdaq100") }]} />}>
      <div data-sector-index={index}>
        {index === "sp500" ? (
          <ReadState read={sp.query} skeleton={skeleton}>
            {(data) => bars(data.items.map((item) => bar(item.id, item.ranks.today, item.periods.today.value,
              tip(item.id, item.etf, item.ranks.today))))}
          </ReadState>
        ) : (
          <ReadState read={ndx.query} skeleton={skeleton}>
            {(data) => bars(data.items.map((item) => bar(item.id, item.rank, item.today.value,
              tip(item.id, null, item.rank, item))))}
          </ReadState>
        )}
      </div>
      <p className="mt-2 flex flex-wrap gap-x-2 text-caption text-muted-foreground" data-sector-basis>
        {index === "sp500"
          ? <TodayBasis data={sp.query.data ?? { items: [] }} />
          : <TodayBasis data={{ items: members?.items.map((item) => ({ periods: { today: item.today } })) ?? [] }} />}
        {index === "ndx100" && <span>{t("ui.sectors.ndx_estimate")}</span>}
        {members && index === "ndx100" && members.unclassified_count > 0
          && <span>{t("ui.sectors.ndx_unclassified", { count: members.unclassified_count })}</span>}
        {late && <RefreshError error={late} className="text-destructive" />}
      </p>
    </Card>
  );
}
