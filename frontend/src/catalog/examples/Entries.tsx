import { useState } from "react";
import { wholeNumber } from "@/components/ui/draft-input";
import { Input, NumberInput, Textarea } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Case, useText } from "../Case";

export default function Entries() {
  const say = useText("Entries");
  const [text, setText] = useState("AAPL");
  const [day, setDay] = useState("2026-12-23");
  const [sessions, setSessions] = useState("20");
  const [basis, setBasis] = useState("close");
  const options = ["close", "open", "long"].map((value) => ({ value, label: say(`basis.${value}`) }));
  return (
    <>
      <Case name={say("input")}>
        <Input aria-label={say("ticker")} value={text} onChange={(event) => setText(event.target.value)} />
        <Input aria-label={say("search")} type="search" className="w-72" placeholder={say("search")} />
        <Input aria-label={say("day")} type="date" value={day} onChange={(event) => setDay(event.target.value)} />
      </Case>
      <Case name={say("number")}>
        <NumberInput aria-label={say("sessions")} unit={say("sessions")} value={sessions}
          accepts={(value) => wholeNumber(value, 1, 250)} onValue={setSessions} />
        <NumberInput aria-label={say("percent")} unit="%" value="2.5" accepts={() => true} onValue={() => undefined} />
      </Case>
      <Case name={say("select")}>
        <Select aria-label={say("basis")} options={options} value={basis} onValue={setBasis} />
      </Case>
      <Case name={say("select.narrow")}>
        <Select aria-label={say("basis")} className="w-36" options={options} value={basis} onValue={setBasis} />
      </Case>
      <Case name={say("disabled")}>
        <Input disabled aria-label={say("ticker")} value={text} readOnly />
        <Select disabled aria-label={say("basis")} options={options} value={basis} />
      </Case>
      <Case name={say("invalid")}>
        <Input aria-invalid aria-label={say("ticker")} defaultValue="AAPL?" />
        <Select aria-invalid aria-label={say("basis")} options={options} value={basis} onValue={setBasis} />
      </Case>
      <Case name={say("textarea")} wide>
        <Textarea aria-label={say("textarea")} defaultValue={say("textarea.text")} />
        <Textarea disabled rows={2} aria-label={say("disabled")} defaultValue={say("textarea.text")} />
      </Case>
    </>
  );
}
