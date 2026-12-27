import { useState } from "react";
import { ChoiceChip } from "@/components/ui/choice-chip";
import { Case, useText } from "../Case";

export default function ChoiceChipExample() {
  const say = useText("ChoiceChip");
  const [days, setDays] = useState("30");
  const [person, setPerson] = useState("a");
  return (
    <>
      <Case name={say("choices")}>
        <ChoiceChip label={say("period")} value={days} onValue={setDays} changed={days !== "30"} note={say("note")}
          options={["7", "30", "90"].map((value) => ({ value, label: say(`days.${value}`) }))} />
      </Case>
      <Case name={say("groups")}>
        <ChoiceChip label={say("person")} value={person} onValue={setPerson}
          options={["a", "b", "c", "long"].map((value) => ({ value, label: say(`person.${value}`), group: say(value === "a" || value === "b" ? "officers" : "funds") }))} />
      </Case>
      <Case name={say("disabled")}>
        <ChoiceChip disabled label={say("period")} value="30" onValue={() => undefined} options={[{ value: "30", label: say("days.30") }]} />
      </Case>
    </>
  );
}
