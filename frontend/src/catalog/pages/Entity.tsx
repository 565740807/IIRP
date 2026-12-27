import { useMemo, useState } from "react";
import { EntityLayout } from "@/components/layout/entity-layout";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Segmented } from "@/components/ui/segmented";
import { SignedValue } from "@/components/ui/signed-value";
import { TrendChart } from "@/components/ui/trend-chart";
import { dailyBars } from "../chartData";
import { useText } from "../Case";
import type { PageProps } from "../Stage";
import { Facts, Heat, TradeRows } from "../sample";

const DAYS: Record<string, number> = { "1m": 21, "3m": 63, "6m": 126, "1y": 252 };
const BARS = dailyBars(252, 17);
const TOPICS = ["overview", "insider", "earnings", "prices", "filings"];

function Topic({ topic }: { topic: string }) {
  const say = useText("Pages");
  return (
    <div data-topic={topic}>
      <Card plain id={topic} className="pb-block-y" title={say(`topic.${topic}`)} note={say("6m")}>
        <p className="text-display font-semibold text-down">−$25.85M</p>
      </Card>
      <Card plain title={say("next")}><Facts rows={["jobs", "cpi", "earnings"]} /></Card>
      <Card plain title={say("levels")}><Facts rows={["high", "low"]} /></Card>
      <Card plain title={say("news")}><Facts rows={["news.0", "news.1", "news.2", "news.3"]} /></Card>
    </div>
  );
}

export default function EntityPage({ has }: PageProps) {
  const say = useText("Pages");
  const [topic, setTopic] = useState("overview");
  const [span, setSpan] = useState("6m");
  const bars = useMemo(() => BARS.slice(-DAYS[span]), [span]);
  return (
    <EntityLayout
      head={(
        <header className="flex flex-wrap items-start gap-x-3.5 gap-y-2">
          <div className="mr-auto min-w-0">
            <h1 className="flex flex-wrap items-baseline gap-x-2 text-body font-semibold">
              {say("company")}
              <span className="text-table font-normal text-muted-foreground">SAMP · {say("close")}</span>
            </h1>
            <p className="flex flex-wrap items-baseline gap-x-3">
              <b className="text-price font-semibold tracking-tight">$154.07</b>
              <SignedValue value={0.0166} as="ratio" className="text-body font-semibold" />
            </p>
            {has("changes") && <p className="text-table text-muted-foreground">{say("changes")}</p>}
          </div>
          <Segmented label={say("range")} value={span} onValue={setSpan}
            options={Object.keys(DAYS).map((value) => ({ value, label: say(value) }))} />
        </header>
      )}
      chart={<TrendChart bars={bars} label={say("company")} />}
      chartFoot={has("foot") && <p className="pt-1 text-caption text-muted-foreground">{say("foot")}</p>}
      topics={<Segmented fill label={say("topics")} value={topic} onValue={setTopic}
        options={TOPICS.map((value) => ({ value, label: say(`topic.${value}`) }))} />}
      topicKey={topic}
      topic={<Topic key={topic} topic={topic} />}
      second={has("second") && <Topic topic={topic === "insider" ? "overview" : "insider"} />}
      below={(
        <>
          {has("trades") && <Card id="trades" title={say("trades")} note="24" scroll><TradeRows count={24} /></Card>}
          {has("months") && <Card id="months" title={say("months")} note="%" scroll><Heat /></Card>}
        </>
      )}
      pages={has("pages") && (
        <div className="flex flex-wrap gap-2">
          <h2 className="w-full text-block font-semibold">{say("pages")}</h2>
          {["checkup", "splits", "quotes", "falls"].map((key) => (
            <Button key={key} variant="secondary" size="control">{say(key)}</Button>
          ))}
        </div>
      )}
    />
  );
}
