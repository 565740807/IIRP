import { Star } from "lucide-react";
import { Tag } from "@/components/ui/tag";
import { Case, useText } from "../Case";

const TONES = ["neutral", "strong", "up", "down", "warn", "doubt"] as const;

export default function Tags() {
  const say = useText("Tag");
  return (
    <>
      <Case name={say("tones")}>
        {TONES.map((tone) => <Tag key={tone} tone={tone}>{say(`tone.${tone}`)}</Tag>)}
      </Case>
      <Case name={say("card")} className="rounded-block bg-card px-block-x py-block-y">
        {TONES.map((tone) => <Tag key={tone} tone={tone}>{say(`tone.${tone}`)}</Tag>)}
      </Case>
      <Case name={say("icon")}>
        <Tag><Star aria-hidden />{say("tone.neutral")}</Tag>
      </Case>
      <Case name={say("long")} className="max-w-48">
        <Tag>{say("long.text")}</Tag>
      </Case>
    </>
  );
}
