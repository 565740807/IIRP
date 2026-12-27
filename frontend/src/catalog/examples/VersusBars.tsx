import { useState } from "react";
import { VersusBars } from "@/components/ui/versus-bars";
import { Case, useText } from "../Case";

export default function VersusBarsExample() {
  const say = useText("VersusBars");
  const [picked, setPicked] = useState("");
  const rows = [
    { key: "today", name: say("today"), up: 67, down: 70 },
    { key: "month", name: say("month"), up: 1068, down: 124 },
    { key: "amended", name: say("amended"), up: 0, down: 56 },
    { key: "none", name: say("none"), up: 12, down: null },
  ];
  const heads = { up: `↑ ${say("up")}`, down: `↓ ${say("down")}` };
  return (
    <>
      <Case name={say("plain")}>
        <VersusBars rows={rows} heads={heads} label={say("plain")} className="w-full" />
      </Case>
      <Case name={say("pick")}>
        <VersusBars rows={rows.map((row) => ({ ...row, still: row.key === "amended" }))} label={say("pick")}
          onPick={(key, side) => setPicked(`${key} ${side}`)}
          pickLabel={(row, side) => `${row.name}, ${say(side)}`} className="w-full" />
        <span className="text-caption text-muted-foreground">{picked || "—"}</span>
      </Case>
    </>
  );
}
