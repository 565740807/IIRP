import { useState } from "react";
import { ListLayout } from "@/components/layout/list-layout";
import { PageHead } from "@/components/layout/page-head";
import { ChartSpace } from "@/components/layout/chart-space";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Chip } from "@/components/ui/chip";
import { DataList } from "@/components/ui/data-list";
import { Field } from "@/components/ui/field";
import { FilterRow } from "@/components/ui/filter-row";
import { Input } from "@/components/ui/input";
import { useListColumns } from "@/components/ui/list-columns";
import { PreviewPane, usePreview } from "@/components/ui/preview-pane";
import { Segmented } from "@/components/ui/segmented";
import { TrendChart } from "@/components/ui/trend-chart";
import { formatMoney } from "@/lib/format";
import { dailyBars } from "../chartData";
import { useText } from "../Case";
import type { PageProps } from "../Stage";
import { Facts, useTradeColumns, useTrades } from "../sample";

const BARS = dailyBars(126);

/** What the right part stays beside: a form longer than the window. */
function Form() {
  const say = useText("Pages");
  return (
    <div className="space-y-2">
      {Array.from({ length: 24 }, (_, index) => (
        <Field key={index} name={say(`person.${index % 4}`)} note={say("note")}><Input /></Field>
      ))}
    </div>
  );
}

/** `&without=list`: a form with a summary that stays, below it where there is no room beside it;
 * `&without=few`: more tabs than fit; `&without=first`: the last of them is the current one. */
export default function ListPage({ has }: PageProps) {
  const say = useText("Pages");
  const rows = useTrades(600);
  const list = useListColumns("catalog.pages.list", useTradeColumns());
  const [side, setSide] = useState("all");
  const [id, setId] = useState<string | null>("trade-0");
  const preview = usePreview();
  const tabs = ["latest", "large", "people", ...(has("few") ? [] : ["quotes", "falls", "checkup", "months", "levels"])];
  const head = (
    <PageHead title={say("insiders")} tabsLabel={say("insiders")} current={has("first") ? tabs[0] : tabs.at(-1)}
      tabs={tabs.map((key) => ({ key, label: say(key), to: `?tab=${key}` }))}
      back={has("back") ? { to: "/", label: say("home") } : undefined}
      time={{ full: say("time.full"), short: say("time.short") }} note={has("note") && say("note")}
      actions={has("actions") && <Button variant="secondary" size="control">{say("find")}</Button>} />
  );
  if (!has("list")) return (
    <ListLayout stay head={head}
      preview={<Card title={say("trade")}><Facts rows={["high", "low", "jobs", "cpi"]} /></Card>}>
      <Form />
    </ListLayout>
  );
  return (
    <ListLayout
      head={head}
      filters={has("filters") && (
        <FilterRow label={say("filters")} count={rows.length} end={list.settings}
          primary={<Segmented label={say("side")} value={side} onValue={setSide}
            options={["all", "buy", "sell"].map((value) => ({ value, label: say(value) }))} />}
          facets={<Chip label={say("sectors")} value={say("all")} menu />} />
      )}
      summary={has("summary") && <p className="text-table text-muted-foreground">{say("line")}</p>}
      preview={has("preview") && (
        <PreviewPane preview={preview} id={id} label={say("trade")}
          head={<Button size="control" variant="secondary">{say("open")}</Button>}>
          {(shown) => {
            const row = rows.find((one) => one.id === shown);
            return row && (
              <div className="flex flex-col gap-3">
                <p className="text-body font-semibold">{row.person} · {row.company}</p>
                <p className="text-display font-semibold">{formatMoney(row.amount)}</p>
                <ChartSpace className="flex-none"><TrendChart bars={BARS} label={row.company} /></ChartSpace>
                <Facts rows={["high", "low", "jobs", "cpi"]} />
              </div>
            );
          }}
        </PreviewPane>
      )}
    >
      <DataList height="fit" label={say("trades")} rows={rows} rowId={(row) => row.id} columns={list.columns}
        selected={id} onSelect={setId} onOpen={preview.show} href={(row) => `/transactions/${row.id}`} />
    </ListLayout>
  );
}
