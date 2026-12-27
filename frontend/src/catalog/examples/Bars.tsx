import { useState } from "react";
import { SignedBars, StackedBar } from "@/components/ui/bars";
import { Case, useText } from "../Case";

export default function BarsExample() {
  const say = useText("Bars");
  const [picked, setPicked] = useState<string | null>("tech");
  const rows = [
    { key: "tech", name: say("tech"), value: 0.0184 },
    { key: "health", name: say("health"), value: "-0.0092" },
    { key: "services", name: say("services"), value: 0.0031 },
    { key: "energy", name: say("energy"), value: 0 },
    { key: "none", name: say("missing"), value: null },
  ];
  const counts = [
    { key: "up", name: say("up"), value: 214 }, { key: "down", name: say("down"), value: 96 },
    { key: "box", name: say("flat"), value: 1240 },
  ];
  const parts = [
    { key: "buy", name: say("bought"), value: 12.4, text: "$12.4M", tone: "up" as const },
    { key: "sell", name: say("sold"), value: 38.1, text: "$38.1M", tone: "down" as const },
    { key: "plan", name: say("planned"), value: 0, text: "$0", tone: "muted" as const },
  ];
  return (
    <>
      <Case name={say("signed")}>
        <SignedBars rows={rows} label={say("signed")} className="w-full" />
      </Case>
      <Case name={say("pick")}>
        <SignedBars rows={rows.map((row) => ({ ...row, note: say("times") }))} label={say("pick")}
          selected={picked} onPick={setPicked} className="w-full" />
      </Case>
      <Case name={say("link")}>
        <SignedBars rows={rows.map((row, place) => ({ ...row, lead: place + 1, to: "/", tip: say("more") }))}
          label={say("link")} dense className="w-full" />
      </Case>
      <Case name={say("counts")}>
        <SignedBars rows={counts} label={say("counts")} unit="count" from="start"
          className="w-full" />
      </Case>
      <Case name={say("stacked")}>
        <StackedBar parts={parts} label={say("stacked")} names className="w-full" />
      </Case>
      <Case name={say("bare")}>
        <StackedBar parts={parts} label={say("bare")} className="w-full" />
      </Case>
      <Case name={say("thin")}>
        <StackedBar thin label={say("thin")} className="w-10" parts={parts.map((part, index) =>
          ({ ...part, value: [3, 5, 2][index], tone: (["up", "ink", "faint"] as const)[index] }))} />
      </Case>
    </>
  );
}
