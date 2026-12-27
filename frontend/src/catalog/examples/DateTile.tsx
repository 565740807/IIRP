import { DateTile } from "@/components/ui/date-tile";
import { Case, useText } from "../Case";

export default function DateTileExample() {
  const say = useText("DateTile");
  return (
    <Case name={say("days")}>
      {["2026-12-24", "2027-01-08", "2027-09-30"].map((day) => <DateTile key={day} day={day} />)}
    </Case>
  );
}
