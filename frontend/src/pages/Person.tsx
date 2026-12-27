import { useState } from "react";
import { useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { tm } from "@/i18n";
import { ENTITY_EXTENSIONS } from "@/features";
import { EntityExtensions, EntitySlot } from "@/lib/entityExtensions";
import { useOriginCrumb } from "@/lib/pages";
import { HistoryFailure } from "@/components/entity/HistoryFailure";
import { SecButton, useFetchWords, useSecFetch } from "@/components/entity/SecFetch";
import { useEntityHistory, useEntityRange } from "@/components/entity/useEntityHistory";
import { NControl } from "@/components/insider/NControl";
import { RangeControl } from "@/components/insider/RangeControl";
import { TradeDetail } from "@/components/insider/trade/TradeDetail";
import { Cell } from "@/components/layout/cells";
import { PageHead } from "@/components/layout/page-head";
import { StudyLayout } from "@/components/layout/study-layout";
import { PersonAnswer } from "@/components/person/PersonAnswer";
import { PersonChart } from "@/components/person/PersonChart";
import { PersonTrades } from "@/components/person/PersonTrades";
import { FloatingWindowNote } from "@/components/prices/PriceWaitNote";
import { PreviewPane, usePreview } from "@/components/ui/preview-pane";
import { Skeleton } from "@/components/ui/skeleton";

/** Another person opened from this page starts with nothing chosen. */
export function PersonPage() {
  const { id = "" } = useParams();
  return <Person key={id} id={id} />;
}

/** An insider's page: what their trades in the range add up to, one company's daily candles with
 * them (the company chosen, most trades first), and the trades, each opening at the side. */
function Person({ id }: { id: string }) {
  const { t } = useTranslation();
  const { to = "/insiders", label, state } = useOriginCrumb();
  const [range, setRange] = useEntityRange("person");
  const [selected, setSelected] = useState<string | null>(null);
  const [company, setCompany] = useState<string | null>(null);
  const preview = usePreview();
  const read = useEntityHistory("person", id, range);
  const { data, companies, loading, name, nameLoading, windows, rows } = read;
  const fetch = useSecFetch({ kind: "person", id, name, range });
  const fetched = useFetchWords(fetch);
  const ticker = company && companies.some((item) => item.ticker === company) ? company : companies[0]?.ticker ?? null;
  const chosen = rows.some((row) => row.id === selected) ? selected : null;
  // A row of another company brings its candles, so that its mark is on the chart.
  const choose = (row: string) => {
    setSelected(row);
    const code = rows.find((item) => item.id === row)?.ticker;
    if (code) setCompany(code);
  };
  return (
    <EntityExtensions sources={ENTITY_EXTENSIONS}
      entity={{ kind: "person", id, name, ticker: data?.entity.ticker, ready: !!data }}>
      <StudyLayout
        // Until the filings arrive the name is only known from the link that opened the page.
        head={<PageHead back={{ to, label, state }} title={nameLoading ? <Skeleton className="h-6 w-56" /> : name}
          after={<><EntitySlot name="actions" /><span className="text-caption text-muted-foreground tabular-nums">CIK {Number(id) || id}</span></>}
          time={!fetch.running && <span title={tm(fetch.fetch?.error) || undefined}>{fetched ?? t("ui.entity.fetch.local_only")}</span>}
          actions={<SecButton state={fetch} missing={data?.status === "NOT_FETCHED"} />} />}
        filters={<div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <RangeControl range={range} onChange={setRange} />
          <NControl today={windows.today} />
        </div>}
        notice={<HistoryFailure read={read} />}
        answer={(data || loading) && <PersonAnswer read={read} />}
      >
        {/* A failed read has no company to chart; its message stands alone. */}
        {(data || loading) && <>
          <Cell span={12} chart>
            <PersonChart read={read} ticker={ticker} onTicker={setCompany} selected={chosen} onSelect={choose} />
          </Cell>
          <Cell span={12}>
            <PersonTrades read={read} selected={chosen} onSelect={choose} onOpen={preview.show} />
          </Cell>
        </>}
        <Cell span={12}><EntitySlot name="sections" /></Cell>
      </StudyLayout>
      <FloatingWindowNote windows={windows} />
      <PreviewPane sheetOnly preview={preview} id={chosen} label={t("ui.page.transaction")}>
        {(row) => <TradeDetail id={row} />}
      </PreviewPane>
    </EntityExtensions>
  );
}
