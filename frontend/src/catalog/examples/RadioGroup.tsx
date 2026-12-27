import { useState } from "react";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { RadioGroup } from "@/components/ui/radio-group";
import { Case, useText } from "../Case";

export default function RadioGroupExample() {
  const say = useText("RadioGroup");
  const [market, setMarket] = useState("sp500");
  const [scope, setScope] = useState("all");
  return (
    <>
      <Case name={say("usual")}>
        <RadioGroup name="catalog-market" label={say("usual")} value={market} onValue={setMarket} options={[
          { value: "sp500", label: say("sp500") }, { value: "none", label: say("none") },
          { value: "other", label: say("other"),
            beside: <Input aria-label={say("other")} placeholder="QQQ" className="w-full" /> },
        ]} />
      </Case>
      <Case name={say("field")}>
        <Field group stack name={say("scope")} note={say("scope.note")}>
          <RadioGroup name="catalog-scope" value={scope} onValue={setScope} options={[
            { value: "all", label: say("long"), note: say("long.note") },
            { value: "one", label: say("none"), disabled: true },
          ]} />
        </Field>
      </Case>
    </>
  );
}
