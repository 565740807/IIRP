import { Disclosure } from "@/components/ui/disclosure";
import { Case, useText } from "../Case";

export default function Disclosures() {
  const say = useText("Disclosure");
  return (
    <Case name={say("line")} className="max-w-md">
      <Disclosure className="w-full text-table" summary={<span className="font-semibold">{say("summary")}</span>} more={say("more")}>
        <p className="text-muted-foreground">{say("content")}</p>
      </Disclosure>
    </Case>
  );
}
