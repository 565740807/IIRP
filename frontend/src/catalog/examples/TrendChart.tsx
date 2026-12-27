import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { TrendChart, type ChartRead } from "@/components/ui/trend-chart";
import { formatDay, formatPrice } from "@/lib/format";
import type { TodayCandle } from "@/lib/todayCandle";
import { dailyBars } from "../chartData";
import { Case, useText } from "../Case";

const HALF = dailyBars(126);
const YEARS = dailyBars(1250, 11, 0.0003);
const MONTH = dailyBars(21, 5, -0.004);
const NO_VOLUME = HALF.map((bar) => ({ ...bar, volume: null }));
const TODAY = { date: "2026-12-22", state: "intraday", complete: true, open: "205", high: "209",
  low: "203", close: "207.5", fetched_at: "2026-12-22T18:00:00Z", quoted_at: "2026-12-22T18:00:00Z",
} as TodayCandle;
const NONE: never[] = [];
const at = (index: number) => HALF[index].date;

/** The marks drawn, the same objects until the language changes: new ones redraw the chart. */
function useMarks() {
  const say = useText("TrendChart");
  const { i18n } = useTranslation();
  return useMemo(() => {
    const trade = (index: number, side: "buy" | "sell", size = 14) => ({
      id: `${side}-${index}`, date: at(index), price: Number(HALF[index].close), side, size,
      label: `${formatDay(at(index))} · ${say(side)}` });
    const markers = [trade(20, "sell"), trade(47, "buy", 18), trade(90, "sell"), trade(110, "sell", 20)];
    const many = Array.from({ length: 60 }, (_, index) =>
      trade(index * 2 + 3, index % 3 ? "sell" : "buy"));
    const layers = [
      { id: "levels", tone: "up" as const, levels: [{ price: 215, label: say("target") }],
        segments: [{ start: { date: at(70), price: 190 }, end: { date: at(125), price: 205 } }] },
      { id: "filings", points: [{ date: at(30), shape: "square" as const, tone: "ok" as const,
        label: say("filing") }, { date: at(95), shape: "square" as const, tone: "warn" as const,
        label: say("filing") }] },
    ];
    return { markers, many, layers, report: [{ date: MONTH[9].date, label: say("report") }],
      month: [{ start: at(62), end: at(82), tone: "focus" as const, label: say("month") }],
      overnight: { price: 209, label: say("overnight") } };
  }, [i18n.language]); // eslint-disable-line react-hooks/exhaustive-deps
}

export default function TrendChartExample() {
  const say = useText("TrendChart");
  const { markers, many, layers, report, month, overnight } = useMarks();
  const [read, setRead] = useState<ChartRead | null>(null);
  const [picked, setPicked] = useState<string | null>(null);
  const [kind, setKind] = useState<"line" | "candles">("line");
  const shown = read ?? { ...HALF.at(-1)!, close: Number(HALF.at(-1)!.close) };
  return (
    <>
      <Case name={say("header")} wide>
        <div className="w-full space-y-2">
          <p className="flex items-baseline gap-3 text-body" data-read={read?.date ?? ""}>
            <b className="text-figure tabular-nums">{formatPrice(shown.close)}</b>
            <span className="text-muted-foreground">{formatDay(shown.date, { year: true })}</span>
            <button type="button" className="min-h-control underline"
              onClick={() => setKind(kind === "line" ? "candles" : "line")}>
              {say(kind === "line" ? "toCandles" : "toLine")}
            </button>
            <span className="text-muted-foreground" data-picked={picked ?? ""}>{picked}</span>
          </p>
          <div className="h-80">
            <TrendChart bars={HALF} label={say("header")} kind={kind} markers={markers}
              layers={layers} selected={picked} onSelect={setPicked} onRead={setRead} />
          </div>
        </div>
      </Case>
      <Case name={say("own")}><div className="h-64 w-full">
        <TrendChart bars={HALF} label={say("own")} markers={markers} today={TODAY}
          overnight={overnight} />
      </div></Case>
      <Case name={say("candles")}><div className="h-64 w-full">
        <TrendChart bars={HALF} label={say("candles")} kind="candles" markers={many} today={TODAY}
          bands={month} />
      </div></Case>
      <Case name={say("falling")}><div className="h-64 w-full">
        <TrendChart bars={MONTH} label={say("falling")}
          lines={report} />
      </div></Case>
      <Case name={say("years")}><div className="h-64 w-full">
        <TrendChart bars={YEARS} label={say("years")} zoom />
      </div></Case>
      <Case name={say("noVolume")}><div className="h-64 w-full">
        <TrendChart bars={NO_VOLUME} label={say("noVolume")} />
      </div></Case>
      <Case name={say("empty")}><div className="h-64 w-full">
        <TrendChart bars={NONE} label={say("empty")} />
      </div></Case>
    </>
  );
}
