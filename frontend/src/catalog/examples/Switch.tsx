import { useState } from "react";
import { Checkbox, Switch } from "@/components/ui/switch";
import { Case, useText } from "../Case";

export default function SwitchExample() {
  const say = useText("Switch");
  const [on, setOn] = useState(true);
  const [off, setOff] = useState(false);
  return (
    <>
      <Case name={say("switch")}>
        <Switch aria-label={say("one")} checked={on} onChecked={setOn} />
        <Switch aria-label={say("two")} checked={off} onChecked={setOff} />
      </Case>
      <Case name={say("switch.disabled")}>
        <Switch disabled aria-label={say("one")} checked onChecked={setOn} />
        <Switch disabled aria-label={say("two")} checked={false} onChecked={setOff} />
      </Case>
      <Case name={say("checkbox")}>
        <Checkbox checked={on} onChecked={setOn}>{say("one")}</Checkbox>
        <Checkbox checked={off} onChecked={setOff}>{say("two")}</Checkbox>
      </Case>
      <Case name={say("checkbox.some")}>
        <Checkbox checked={on && off} some={on || off} onChecked={(all) => { setOn(all); setOff(all); }}>{say("all")}</Checkbox>
      </Case>
      <Case name={say("checkbox.disabled")}>
        <Checkbox disabled checked onChecked={setOn}>{say("one")}</Checkbox>
        <Checkbox disabled checked={false} onChecked={setOff}>{say("two")}</Checkbox>
      </Case>
      <Case name={say("long")}>
        <Checkbox checked={off} onChecked={setOff}>{say("long.text")}</Checkbox>
      </Case>
    </>
  );
}
