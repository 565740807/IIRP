import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { Case, useText } from "../Case";

export default function SheetExample() {
  const say = useText("Sheet");
  const inside = (
    <>
      <SheetHeader><SheetTitle>{say("title")}</SheetTitle></SheetHeader>
      <p className="px-4 text-body">{say("text")}</p>
    </>
  );
  return (
    <>
      <Case name={say("left")}>
        <Sheet>
          <SheetTrigger asChild><Button size="control" variant="secondary">{say("open")}</Button></SheetTrigger>
          <SheetContent side="left" width="320px" belowBar aria-describedby={undefined}>{inside}</SheetContent>
        </Sheet>
      </Case>
      <Case name={say("right")}>
        <Sheet>
          <SheetTrigger asChild><Button size="control" variant="secondary">{say("open")}</Button></SheetTrigger>
          <SheetContent width="400px" aria-describedby={undefined}>{inside}</SheetContent>
        </Sheet>
      </Case>
    </>
  );
}
