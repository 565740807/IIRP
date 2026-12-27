import { Details } from "@/components/ui/details";
import { Case, useText } from "../Case";

export default function DetailsExample() {
  const say = useText("Details");
  return (
    <>
      <Case name={say("closed")}><Details summary={say("summary")}><p className="text-table">{say("text")}</p></Details></Case>
      <Case name={say("open")}><Details open summary={say("summary")}><p className="text-table">{say("text")}</p></Details></Case>
    </>
  );
}
