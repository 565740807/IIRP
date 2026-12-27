import { InfoTip } from "@/components/ui/info";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { Case, useText } from "../Case";

/** What a mouse sees on hover and a finger with a tap. */
export default function TouchTips() {
  const say = useText("TouchTips");
  return (
    <>
      <Case name={say("info")} className="text-body">
        {say("float")}<InfoTip>{say("tip")}</InfoTip>
      </Case>
      <Case name={say("trigger")}>
        <Tooltip>
          <TooltipTrigger asChild><Button size="control" variant="secondary">{say("float")}</Button></TooltipTrigger>
          <TooltipContent>{say("tip")}</TooltipContent>
        </Tooltip>
      </Case>
      <Case name={say("cut")} className="text-body">
        <span className="block w-40 truncate" title={say("tip")}>{say("tip")}</span>
      </Case>
      <Case name={say("title")} className="text-body">
        <span title={say("tip")}>{say("float")}</span>
      </Case>
    </>
  );
}
