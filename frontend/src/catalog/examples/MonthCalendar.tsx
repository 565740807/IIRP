import { useState } from "react";
import { MonthCalendar } from "@/components/ui/month-calendar";
import { Case, useText } from "../Case";

const DAYS: Record<string, number> = { "2026-12-04": 1, "2026-12-10": 5, "2026-12-24": 2 };

export default function MonthCalendarExample() {
  const say = useText("MonthCalendar");
  const [chosen, choose] = useState("2026-12-10");
  return (
    <Case name={say("month")} wide>
      <div className="flex h-128 w-full">
        <MonthCalendar label={say("month")} month={chosen.slice(0, 7)} today="2026-12-04" chosen={chosen} onChoose={choose}
          lines={(day) => Array.from({ length: DAYS[day] ?? 0 }, (_, index) => ({ key: String(index), text: say("event"),
            struck: index === 1 }))}
          more={(count) => `+${count}`} />
      </div>
    </Case>
  );
}
