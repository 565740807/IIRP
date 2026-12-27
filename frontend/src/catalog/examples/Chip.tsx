import { useState } from "react";
import { SlidersHorizontal } from "lucide-react";
import { Chip } from "@/components/ui/chip";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Case, useText } from "../Case";

export default function ChipExample() {
  const say = useText("Chip");
  const [mine, setMine] = useState(true);
  const [large, setLarge] = useState(false);
  return (
    <>
      <Case name={say("menu")}>
        <Popover>
          <PopoverTrigger asChild><Chip menu label={say("market")} value={say("market.all")} /></PopoverTrigger>
          <PopoverContent align="start">{say("choices")}</PopoverContent>
        </Popover>
        <Chip menu changed label={say("window")} value={say("window.90")} />
        <Chip menu label={say("more")} count={2}><SlidersHorizontal className="size-3.5" /></Chip>
      </Case>
      <Case name={say("pressed")}>
        <Chip label={say("mine")} pressed={mine} onClick={() => setMine(!mine)} />
        <Chip label={say("large")} count={38} pressed={large} onClick={() => setLarge(!large)} />
        <Chip label={say("large")} count={38} pressed />
      </Case>
      <Case name={say("disabled")}>
        <Chip disabled menu label={say("market")} value={say("market.all")} />
        <Chip disabled pressed label={say("mine")} />
      </Case>
      <Case name={say("long")}>
        <Chip menu label={say("sector")} value={say("sector.long")} />
      </Case>
    </>
  );
}
