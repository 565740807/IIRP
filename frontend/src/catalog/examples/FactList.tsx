import { FactList } from "@/components/ui/fact-list";
import { SignedValue } from "@/components/ui/signed-value";
import { Case, useText } from "../Case";

export default function FactLists() {
  const say = useText("FactList");
  return (
    <>
      <Case name={say("facts")}>
        <FactList className="w-full" facts={[
          { key: "cap", label: say("cap"), value: "$3.42T" },
          { key: "change", label: say("change"), value: <SignedValue value={-0.84} /> },
          { key: "float", label: say("float"), value: null, info: say("float.info") },
        ]} />
      </Case>
      <Case name={say("long")} className="max-w-72">
        <FactList className="w-full" facts={[
          { key: "name", label: say("long.name"), value: say("long.value") },
          { key: "code", label: say("cap"), value: "0000320193-26-000123-ABCDEFGHIJKLMNOPQRSTUVWXYZ" },
        ]} />
      </Case>
    </>
  );
}
