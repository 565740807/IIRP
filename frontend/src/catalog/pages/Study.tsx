import { useState } from "react";
import { StudyLayout } from "@/components/layout/study-layout";
import { Cell } from "@/components/layout/cells";
import { ChartSpace } from "@/components/layout/chart-space";
import { PageHead } from "@/components/layout/page-head";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Chip } from "@/components/ui/chip";
import { Conclusion } from "@/components/ui/conclusion";
import { Field } from "@/components/ui/field";
import { FilterRow } from "@/components/ui/filter-row";
import { Input } from "@/components/ui/input";
import { QuoteNotice } from "@/components/ui/notice";
import { Segmented } from "@/components/ui/segmented";
import { TrendChart } from "@/components/ui/trend-chart";
import { dailyBars } from "../chartData";
import { useText } from "../Case";
import type { PageProps } from "../Stage";
import { Facts, Heat, Months, Years } from "../sample";

const BARS = dailyBars(126);

/** `&without=result`: before there is one; `&without=stretch`: the last row ends where it ends. */
export default function StudyPage({ has }: PageProps) {
  const say = useText("Pages");
  const [stock, setStock] = useState("0");
  const tabs = ["monthly", "interval", "earn", "events", "calendar", "custom"];
  const head = (
    <PageHead title={say("research")} tabsLabel={say("research")} current="monthly"
      tabs={tabs.map((key) => ({ key, label: say(key), to: `?tab=${key}` }))} time={say("close")} />
  );
  if (!has("result")) return (
    <StudyLayout head={head}
      start={(
        <Card title={say("start")}>
          <div className="flex flex-col gap-3">
            <Field name={say("ticker")}><Input /></Field><Field name={say("years")}><Input /></Field>
            <Button size="control" className="self-start">{say("run")}</Button>
          </div>
        </Card>
      )}
      startAside={has("aside") && <Card title={say("saved")}><Facts rows={["news.0", "news.1"]} /></Card>} />
  );
  return (
    <StudyLayout
      fill={has("stretch")}
      head={head}
      tags={!has("few") && ["line", "candles", "1m", "3m"].map((key) => <Chip key={key} label={say("tag")} value={say(key)} />)}
      notice={!has("few") && <QuoteNotice kind="closed" day="12/18" />}
      filters={(
        <FilterRow label={say("filters")} lead={<Button size="control">{say("conditions")}</Button>}
          end={<span className="text-table text-muted-foreground">{say("conditionsText")}</span>} />
      )}
      answer={(
        <Conclusion note={say("answerNote")} figures={[{ key: "up", label: say("ups"), value: "5 / 10" },
          { key: "best", label: say("best"), value: "+10%", tone: 1 },
          { key: "worst", label: say("worst"), value: "−7%", tone: -1 }]}>{say("answer")}</Conclusion>
      )}
      bar={!has("few") && (
        <Segmented label={say("ticker")} value={stock} onValue={setStock}
          options={["0", "1", "2", "3", "4", "5"].map((value) => ({ value, label: say(`company.${value}`) }))} />
      )}
    >
      <Cell span={8} chart>
        <Card id="medians" title={say("medians")} note={say("mediansNote")}>
          <ChartSpace><TrendChart bars={BARS} label={say("medians")} /></ChartSpace>
        </Card>
        <Card title={say("yearly")} note="%"><Heat /></Card>
      </Cell>
      {has("ranking") && (
        <Cell span={4}><Card title={say("ranking")} note={say("rankingNote")}><Months /></Card></Cell>
      )}
      {!has("few") && (
        <>
          <Cell span={7}><Card id="details" title={say("details")}><Years /></Card></Cell>
          <Cell span={5} chart>
            <Card id="spread" title={say("spread")}><ChartSpace><TrendChart bars={BARS} label={say("spread")} /></ChartSpace></Card>
          </Cell>
          <Cell span={12}><Card title={say("method")}><p className="text-table">{say("answerNote")}</p></Card></Cell>
        </>
      )}
    </StudyLayout>
  );
}
