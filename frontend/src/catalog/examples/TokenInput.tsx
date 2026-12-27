import { useState } from "react";
import { Field } from "@/components/ui/field";
import { TokenInput } from "@/components/ui/token-input";
import { Case, useText } from "../Case";

export default function TokenInputExample() {
  const say = useText("TokenInput");
  const [holds, setHolds] = useState<string[] | null>(["5", "20", "60"]);
  const [bands, setBands] = useState<string[] | null>(null);
  const label = say("holds");
  return (
    <>
      <Case name={say("filled")}>
        <TokenInput numeric label={label} values={holds} onValues={setHolds} placeholder={say("add")} />
      </Case>
      <Case name={say("inherited")}>
        <TokenInput numeric label={label} values={bands} inherited={["3", "5", "8"]} onValues={setBands}
          placeholder={say("add")} />
      </Case>
      <Case name={say("wrong")}>
        <Field name={label} error={say("error")} group>
          <TokenInput numeric invalid label={label} values={["5", "300"]} onValues={() => {}} placeholder={say("add")} />
        </Field>
      </Case>
    </>
  );
}
