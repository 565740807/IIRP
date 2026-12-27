import { Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Case, useText } from "../Case";

const VARIANTS = ["default", "secondary", "outline", "ghost", "destructive"] as const;

export default function ButtonExample() {
  const say = useText("Button");
  return (
    <>
      <Case name={say("variants")}>
        {VARIANTS.map((variant) => <Button key={variant} size="control" variant={variant}>{say("save")}</Button>)}
      </Case>
      <Case name={say("disabled")}>
        {VARIANTS.map((variant) => (
          <Button key={variant} size="control" variant={variant} disabled>{say("save")}</Button>
        ))}
      </Case>
      <Case name={say("icon")}>
        <Button size="control"><Plus />{say("add")}</Button>
        <Button size="control" variant="secondary"><Plus />{say("add")}</Button>
      </Case>
    </>
  );
}
