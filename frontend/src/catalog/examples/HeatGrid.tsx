import { useState } from "react";
import { formatSignedRatio } from "@/lib/format";
import { HeatGrid } from "@/components/ui/heat-grid";
import { Case, useText } from "../Case";

const value = (row: number, column: number) => (((row * 7 + column * 5) % 19) - 9) / 60;

export default function HeatGridExample() {
  const say = useText("HeatGrid");
  const [month, setMonth] = useState("3");
  const columns = Array.from({ length: 12 }, (_, index) => ({ key: String(index + 1), name: say(`m${index + 1}`), current: index === 11 }));
  const years = Array.from({ length: 8 }, (_, index) => ({ key: String(2026 - index), name: 2026 - index }));
  const at = (row: { key: string }, column: { key: string }) => value(2026 - Number(row.key), Number(column.key));
  return (
    <>
      <Case name={say("years")}>
        <HeatGrid className="w-full" label={say("years")} corner={say("year")} columns={columns} rows={years} full={0.1}
          selected={month} onColumn={setMonth}
          cell={(row, column) => ({ text: formatSignedRatio(at(row, column), 1), value: at(row, column),
            open: row.key === "2026" && column.key === "12" })}
          foot={[
            { key: "median", name: say("median"), cell: (column) => ({ text: formatSignedRatio(at({ key: "2022" }, column), 1),
              value: at({ key: "2022" }, column) }) },
            { key: "up", name: say("up"), cell: () => ({ text: "5/8" }) },
          ]} />
      </Case>
      <Case name={say("two")}>
        <HeatGrid className="w-full" label={say("two")} corner={say("term")} columns={columns} full={0.1} tall least={44}
          rows={[{ key: "1", name: say("first") }, { key: "2", name: say("second"), note: say("this"), current: true }]}
          cell={(row, column) => ({ text: formatSignedRatio(value(Number(row.key), Number(column.key)), 1),
            value: value(Number(row.key), Number(column.key)),
            note: row.key === "2" && <span className="rounded-xs bg-card px-1 text-up">+1.2%</span> })} />
      </Case>
    </>
  );
}
