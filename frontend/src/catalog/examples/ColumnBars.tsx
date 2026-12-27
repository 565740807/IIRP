import { useState } from "react";
import { ColumnBars, ColumnKey } from "@/components/ui/column-bars";
import { Case, useText } from "../Case";

const MEDIANS = [0.031, 0.044, -0.012, 0.021, 0.052, -0.034, 0.012, 0.008, -0.021, 0.075, 0.018, 0.005];
const YEARS = [-0.02, 0.152, -0.081, 0.041, 0.24, 0.07, -0.012, -0.17, 0.031, -0.02];
const RUNS = Array.from({ length: 34 }, (_, index) => Math.round(400 * Math.exp(-index / 5)));

export default function ColumnBarsExample() {
  const say = useText("ColumnBars");
  const [month, setMonth] = useState("10");
  const months = MEDIANS.map((value, index) => ({ key: String(index + 1), name: say(`m${index + 1}`), value,
    low: value - 0.09 - (index % 3) * 0.02, high: value + 0.08 + (index % 4) * 0.02 }));
  const years = YEARS.map((value, index) => ({ key: String(2025 - index), name: String(2025 - index), value,
    tick: value * 0.4 + 0.01, open: !index }));
  return (
    <>
      <Case name={say("months")}>
        <div className="h-64 w-full"><ColumnBars label={say("months")} rows={months} digits={1} selected={month} onPick={setMonth} /></div>
        <ColumnKey items={[{ mark: "range", label: say("range") }]} />
      </Case>
      <Case name={say("years")}>
        <div className="h-64 w-full"><ColumnBars label={say("years")} rows={years} /></div>
        <ColumnKey items={[{ mark: "tick", label: say("tick") }, { mark: "open", label: say("open") }]} />
      </Case>
      <Case name={say("counts")}>
        <div className="h-48 w-full"><ColumnBars label={say("counts")} counts
          rows={RUNS.map((value, index) => ({ key: String(index), name: String(index + 1), value, current: index === 6 }))} /></div>
      </Case>
    </>
  );
}
