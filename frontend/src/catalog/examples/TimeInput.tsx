import { useState } from "react";
import { TimeInput } from "@/components/ui/time-input";
import { Field } from "@/components/ui/field";
import { Case, useText } from "../Case";

export default function TimeInputExample() {
  const say = useText("TimeInput");
  const [time, setTime] = useState<string | null>("16:05");
  return (
    <>
      <Case name={say("time")}>
        <Field name={say("name")} note={time ? undefined : say("none")}>
          <TimeInput value={time ?? ""} onValue={setTime} hint={say("hint")} />
        </Field>
      </Case>
      <Case name={say("disabled")}>
        <TimeInput aria-label={say("name")} value="09:30" onValue={() => undefined} hint={say("hint")} disabled />
      </Case>
    </>
  );
}
