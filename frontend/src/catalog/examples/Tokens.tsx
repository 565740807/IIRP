import { useState } from "react";
import { m, useReducedMotion } from "motion/react";
import { Button } from "@/components/ui/button";
import { MOTION_MS, moving, type Move } from "@/lib/motion";
import { cn } from "@/lib/utils";
import { Case, useText } from "../Case";

const GROUNDS = ["bg-background", "bg-rail", "bg-card", "bg-popover", "bg-muted", "bg-pick", "bg-primary"];
const INKS = ["text-foreground", "text-muted-foreground", "text-up", "text-down", "text-ok",
  "text-warn", "text-doubt", "text-destructive"];
const TYPE = ["text-price", "text-display", "text-answer", "text-figure", "text-heading", "text-block",
  "text-body", "text-entry", "text-table", "text-caption"];
const HEIGHTS = ["h-control", "h-row", "h-row-list", "h-topbar"];

export default function Tokens() {
  const say = useText("Tokens");
  const [away, setAway] = useState(false);
  const still = useReducedMotion();
  return (
    <>
      <Case name={say("grounds")}>
        {GROUNDS.map((ground) => (
          <span key={ground} className={cn("rounded-control border px-control-x py-2 text-caption", ground,
            ground === "bg-primary" && "text-primary-foreground")}>{ground}</span>
        ))}
      </Case>
      <Case name={say("inks")}>
        {INKS.map((ink) => <span key={ink} className={cn("text-body font-medium", ink)}>{ink}</span>)}
      </Case>
      <Case name={say("heights")} className="items-end">
        {HEIGHTS.map((height) => (
          <span key={height} className={cn("grid place-items-center rounded-control bg-muted px-control-x text-caption",
            height)}>{height}</span>
        ))}
      </Case>
      <Case name={say("type")} wide className="items-baseline gap-x-6">
        {TYPE.map((type) => <span key={type} className={type}>{say("sample")} {type.slice(5)}</span>)}
      </Case>
      <Case name={say("block")}>
        <div className="w-full rounded-block bg-muted px-block-x py-block-y text-body">{say("block.text")}</div>
      </Case>
      <Case name={say("motion")} className="flex-col flex-nowrap items-stretch">
        <Button variant="secondary" size="control" className="self-start" onClick={() => setAway(!away)}>{say("motion.run")}</Button>
        {(Object.keys(MOTION_MS) as Move[]).map((move) => (
          <div key={move} className="flex items-center gap-3 text-caption">
            <span className="w-28 text-muted-foreground tabular-nums">{move} {MOTION_MS[move]}ms</span>
            <span className="relative h-3 flex-1">
              <m.span className="absolute size-3 rounded-full bg-foreground" initial={false}
                animate={{ left: away ? "90%" : "0%" }} transition={still ? { duration: 0 } : moving(move)} />
            </span>
          </div>
        ))}
      </Case>
    </>
  );
}
