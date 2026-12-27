import { useState } from "react";
import { wholeNumber } from "@/components/ui/draft-input";
import { Field } from "@/components/ui/field";
import { NumberInput, Textarea } from "@/components/ui/input";
import { Segmented } from "@/components/ui/segmented";
import { Select } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Case, useText } from "../Case";

export default function FieldExample() {
  const say = useText("Field");
  const [sessions, setSessions] = useState("60");
  const [low, setLow] = useState("5");
  const [high, setHigh] = useState("3");
  const [on, setOn] = useState(true);
  const [market, setMarket] = useState("sp500");
  const [side, setSide] = useState("buy");
  const markets = ["sp500", "ndx", "all"].map((value) => ({ value, label: say(`market.${value}`) }));
  const accepts = (text: string) => wholeNumber(text, 1, 250);
  return (
    <>
      <Case name={say("beside")} className="flex-col flex-nowrap items-stretch gap-4">
        <Field name={say("sessions")} note={say("sessions.note")}
          onReset={sessions === "20" ? undefined : () => setSessions("20")}>
          <NumberInput unit={say("sessions.unit")} value={sessions} accepts={accepts} onValue={setSessions} />
        </Field>
        <Field name={say("market")}><Select options={markets} value={market} onValue={setMarket} /></Field>
        <Field name={say("notify")} note={say("notify.note")}><Switch checked={on} onChecked={setOn} /></Field>
        <Field name={say("side")}>
          <Segmented value={side} onValue={setSide}
            options={["buy", "sell"].map((value) => ({ value, label: say(`side.${value}`) }))} />
        </Field>
      </Case>
      <Case name={say("wrong")} className="flex-col flex-nowrap items-stretch gap-4">
        <Field group name={say("range")} error={Number(low) > Number(high) && say("range.error")}>
          <NumberInput aria-label={say("low")} className="w-20" value={low} accepts={accepts} onValue={setLow} />
          <NumberInput aria-label={say("high")} className="w-20" value={high} accepts={accepts} onValue={setHigh} />
        </Field>
        <Field name={say("market")} error={say("market.error")} onReset={() => setMarket("sp500")}>
          <Select options={markets} value={market} onValue={setMarket} />
        </Field>
      </Case>
      <Case name={say("changed")} className="flex-col flex-nowrap items-stretch gap-4 pl-3">
        <Field changed name={say("sessions")} was={say("sessions.was")} onReset={() => setSessions("20")}
          error={sessions === "60" ? [say("market.error"), say("sessions.error")] : undefined}>
          <NumberInput unit={say("sessions.unit")} value={sessions} accepts={accepts} onValue={setSessions} />
        </Field>
      </Case>
      <Case name={say("under")} className="flex-col flex-nowrap items-stretch gap-4">
        <Field stack name={say("prompt")} note={say("prompt.note")} onReset={() => undefined}>
          <Textarea defaultValue={say("prompt.text")} />
        </Field>
        <Field stack name={say("market")}>
          <Select className="w-full" options={markets} value={market} onValue={setMarket} />
        </Field>
      </Case>
    </>
  );
}
