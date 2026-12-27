import { Button } from "@/components/ui/button";
import { Conclusion, ConclusionSkeleton } from "@/components/ui/conclusion";
import { StatTile, type StatTileItem } from "@/components/ui/stat-tiles";
import { Case, useText } from "../Case";

export default function ConclusionExample() {
  const say = useText("Conclusion");
  const figures: StatTileItem[] = [
    { key: "up", label: say("up"), value: "7 / 10", info: say("up.info") },
    { key: "best", label: say("best"), value: "+18.2%", tone: 1, detail: "2020", onSelect: () => undefined },
    { key: "worst", label: say("worst"), value: "\u22129.4%", tone: -1, detail: "2018" },
  ];
  return (
    <>
      <Case name={say("three")} wide>
        <Conclusion figures={figures}>{say("answer")}</Conclusion>
      </Case>
      <Case name={say("more")} wide>
        <Conclusion figures={figures} note={say("note")}
          extra={<StatTile id="extra" label={say("extra")} value="0.62" unit={say("extra.unit")} />}
          action={<Button size="control" variant="secondary">{say("change")}</Button>}>{say("long")}</Conclusion>
      </Case>
      <Case name={say("alone")} wide><Conclusion>{say("answer")}</Conclusion></Case>
      <Case name={say("loading")} wide><ConclusionSkeleton figures={3} detail note /></Case>
    </>
  );
}
