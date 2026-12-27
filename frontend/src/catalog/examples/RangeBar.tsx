import { RangeBar } from "@/components/ui/range-bar";
import { Case, useText } from "../Case";

export default function RangeBarExample() {
  const say = useText("RangeBar");
  return (
    <>
      <Case name={say("levels")}>
        <RangeBar low={94} high={106} marks={[
          { key: "low", kind: "span", from: 95.5, to: 97, tone: "down" },
          { key: "open", kind: "span", from: 104, tone: "up" },
          { key: "above", kind: "tick", at: 102, tone: "up" },
          { key: "beyond", kind: "tick", at: 88, tone: "down" },
          { key: "now", kind: "dot", at: 100, tone: "ink" },
        ]} />
      </Case>
      <Case name={say("position")}>
        <RangeBar low={23} high={27} className="w-40" label={say("position")} marks={[
          { key: "floor", kind: "tick", at: 24, tone: "muted" },
          { key: "edge", kind: "tick", at: 25.2, tone: "ink" },
          { key: "before", kind: "ring", at: 24.7, tone: "muted" },
          { key: "now", kind: "dot", at: 25.6, tone: "up" },
        ]} />
      </Case>
    </>
  );
}
