import { useState } from "react";
import { BoxChart, type BoxRow } from "@/components/ui/box-chart";
import { returns, summary } from "../chartData";
import { Case, useText } from "../Case";

const HOLDS = [5, 20, 60, 120];

export default function BoxChartExample() {
  const say = useText("BoxChart");
  const [picked, setPicked] = useState<string | null>(null);
  const [row, setRow] = useState<string | null>(null);
  const group = (key: string, name: string, seed: number, middle: number, points: boolean): BoxRow => {
    const values = returns(seed, 24, middle);
    return { key, name, stats: summary(values), points: points ? values.map((value, index) => ({
      id: `${key}-${index}`, name: String(2003 + index), value, current: index === 23 })) : undefined };
  };
  const plain = HOLDS.map((days, index) =>
    group(String(days), `${days} ${say("days")}`, 5 + index, 0.004 * (index - 1), false));
  return (
    <>
      <Case name={say("plain")}><BoxChart groups={plain} label={say("plain")} /></Case>
      <Case name={say("points")}>
        <div className="w-full" data-picked={picked ?? ""} data-row={row ?? ""}>
          <BoxChart groups={HOLDS.map((days, index) => group(String(days), `${days} ${say("days")}`,
            5 + index, 0.004 * (index - 1), true))} label={say("points")} rowHeight={48}
            selected={picked} onSelect={setPicked} onGroup={setRow} />
        </div>
      </Case>
      <Case name={say("long")}>
        <BoxChart label={say("long")} rowHeight={48} groups={[
          group("a", say("longName"), 31, 0.01, false), group("b", say("shortName"), 32, -0.02, false),
          { key: "c", name: say("none"), stats: { n: 0, whisker_low: null, q25: null, median: null,
            q75: null, whisker_high: null } }]} />
      </Case>
    </>
  );
}
