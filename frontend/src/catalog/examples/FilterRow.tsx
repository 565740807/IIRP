import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Chip } from "@/components/ui/chip";
import { FilterRow } from "@/components/ui/filter-row";
import { Segmented } from "@/components/ui/segmented";
import { Case, useText } from "../Case";

export default function FilterRowExample() {
  const say = useText("FilterRow");
  const [side, setSide] = useState("all");
  const primary = (
    <Segmented label={say("side")} value={side} onValue={setSide}
      options={["all", "buy", "sell"].map((value) => ({ value, label: say(value) }))} />
  );
  const facets = (changed?: string) => ["sector", "time", "role"].map((name) => (
    <Chip key={name} menu label={say(name)} value={say(`${name}.value`)} changed={name === changed} />
  ));
  return (
    <>
      <Case name={say("plain")} wide>
        <FilterRow className="w-full" label={say("label")} primary={primary} facets={facets()}
          more={<p>{say("more")}</p>} count={1204} />
      </Case>
      <Case name={say("changed")} wide>
        <FilterRow className="w-full" label={say("label")} primary={primary} facets={facets("sector")}
          lead={<Button size="control">{say("new")}</Button>}
          more={<p>{say("more")}</p>} moreChanged={2} count={38} total={1204}
          onReset={() => setSide("all")} end={<span>{say("time.end")}</span>}
          applied={[{ id: "amount", label: say("amount"), onRemove: () => undefined },
            { id: "plan", label: say("plan"), onRemove: () => undefined }]} />
      </Case>
      <Case name={say("reading")} wide>
        <FilterRow className="w-full" label={say("label")} primary={primary} facets={facets()} />
      </Case>
    </>
  );
}
