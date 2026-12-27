import { useState } from "react";
import { useLocation } from "react-router-dom";
import { Segmented, SegmentedLinks } from "@/components/ui/segmented";
import { Case, useText } from "../Case";

const RANGES = ["1m", "3m", "6m", "1y", "3y", "5y", "10y", "all"] as const;
const TOPICS = ["overview", "insider", "earnings", "seasonal", "events", "checkup"] as const;

export default function SegmentedExample() {
  const say = useText("Segmented");
  const [range, setRange] = useState<string>("6m");
  const [last, setLast] = useState<string>("all");
  const [side, setSide] = useState<string>("all");
  const [topic, setTopic] = useState<string>("overview");
  const place = new URLSearchParams(useLocation().search).get("tab") ?? "overview";
  const ranges = RANGES.map((value) => ({ value: value as string, label: say(`range.${value}`) }));
  const sides = ["all", "buy", "sell"].map((value) => ({ value, label: say(`side.${value}`) }));
  return (
    <>
      <Case name={say("few")}>
        <Segmented label={say("side")} options={sides} value={side} onValue={setSide} />
      </Case>
      <Case name={say("ranges")}>
        <Segmented label={say("range")} options={ranges} value={range} onValue={setRange} />
      </Case>
      <Case name={say("narrow")}>
        <div className="w-56 min-w-0">
          <Segmented label={say("range")} options={ranges} value={last} onValue={setLast} />
        </div>
      </Case>
      <Case name={say("fill")}>
        <Segmented fill label={say("topic")} value={topic} onValue={setTopic}
          options={TOPICS.map((value) => ({ value: value as string, label: say(`topic.${value}`) }))} />
      </Case>
      <Case name={say("links")}>
        <SegmentedLinks label={say("links")} value={place}
          options={TOPICS.map((value) => ({ value: value as string, label: say(`topic.${value}`), to: `?tab=${value}` }))} />
      </Case>
      <Case name={say("one_disabled")}>
        <Segmented label={say("side")} value={side} onValue={setSide}
          options={sides.map((option) => ({ ...option, disabled: option.value === "sell" }))} />
      </Case>
      <Case name={say("disabled")}>
        <Segmented disabled label={say("side")} options={sides} value={side} onValue={setSide} />
      </Case>
    </>
  );
}
