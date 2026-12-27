import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { CompareChart, type CompareLine } from "@/components/ui/compare-chart";
import { path, sessions } from "../chartData";
import { Case, useText } from "../Case";

const DAYS = sessions(240);
const SECTOR = path(3, 240, 1, 0.0012, 0.02);
const INDEX = path(9, 240, 1, 0.0011, 0.014);
const OFFSETS = Array.from({ length: 71 }, (_, index) => index - 10);
const EXCESS = path(21, 71, 1, 0.0004, 0.006).map((value) => value - 1);
const LOW = EXCESS.map((value, index) => value - 0.001 * Math.sqrt(index + 1));
const HIGH = EXCESS.map((value, index) => value + 0.001 * Math.sqrt(index + 1));
const NONE: never[] = [];
const YEAR_DAYS = Array.from({ length: 60 }, (_, index) => index);

/** The lines drawn, the same objects until the language changes: new ones redraw the chart. */
function useLines() {
  const say = useText("CompareChart");
  const { i18n } = useTranslation();
  return useMemo(() => {
    const two: CompareLine[] = [
      { id: "own", name: say("sector"), values: SECTOR, strong: true },
      { id: "index", name: say("index"), values: INDEX, tone: "muted" },
    ];
    const close: CompareLine[] = [
      { id: "a", name: say("long"), values: INDEX, strong: true },
      { id: "b", name: say("index"), values: INDEX.map((value) => value * 1.002), tone: "muted" },
      { id: "c", name: say("standIn"), values: INDEX.map((value) => value * 0.999), dashed: true },
    ];
    const years: CompareLine[] = [
      ...Array.from({ length: 16 }, (_, index) => ({ id: String(2010 + index),
        name: String(2010 + index), faint: true,
        values: path(40 + index, 60, 1, 0.001, 0.02).map((value) => (value - 1) * 100) })),
      { id: "median", name: say("median"), strong: true,
        values: path(70, 60, 1, 0.001, 0.004).map((value) => (value - 1) * 100) },
      { id: "2026", name: "2026", tone: "accent" as const, strong: true,
        values: path(71, 60, 1, 0.002, 0.02).map((value, day) => day < 38 ? (value - 1) * 100 : null) },
    ];
    const mean: CompareLine[] = [{ id: "mean", name: say("mean"), values: EXCESS, strong: true }];
    return { two, close, years, mean, band: { name: say("range"), low: LOW, high: HIGH } };
  }, [i18n.language]); // eslint-disable-line react-hooks/exhaustive-deps
}

export default function CompareChartExample() {
  const say = useText("CompareChart");
  const { two, close, years, mean, band } = useLines();
  const [picked, setPicked] = useState<string | null>(null);
  return (
    <>
      <Case name={say("level")}><div className="h-64 w-full">
        <CompareChart lines={two} x={DAYS} label={say("level")} unit="level" base={1} />
      </div></Case>
      <Case name={say("offsets")}><div className="h-64 w-full">
        <CompareChart lines={mean}
          x={OFFSETS} label={say("offsets")} base={0} mark={{ x: 0, label: say("event") }}
          band={band} />
      </div></Case>
      <Case name={say("meeting")}><div className="h-64 w-full">
        <CompareChart lines={close} x={DAYS} label={say("meeting")} unit="level" />
      </div></Case>
      <Case name={say("many")} wide><div className="h-72 w-full" data-picked={picked ?? ""}>
        <CompareChart lines={years} x={YEAR_DAYS} label={say("many")} unit="percent" base={0}
          focus={picked} onPick={setPicked} />
      </div></Case>
      <Case name={say("empty")}><div className="h-64 w-full">
        <CompareChart lines={NONE} x={NONE} label={say("empty")} />
      </div></Case>
    </>
  );
}
