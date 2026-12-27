import { BoxBar, boxDomain } from "@/components/ui/box-bar";
import { SignedValue } from "@/components/ui/signed-value";
import { Case, useText } from "../Case";

export default function BoxBarExample() {
  const say = useText("BoxBar");
  const rows = [
    { key: "up", low: -0.12, q1: -0.03, median: 0.02, q3: 0.08, high: 0.17 },
    { key: "down", low: -0.24, q1: -0.11, median: -0.04, q3: 0.02, high: 0.09 },
    { key: "none", low: null, q1: null, median: null, q3: null, high: null },
  ];
  const domain = boxDomain(rows);
  return (
    <Case name={say("rows")}>
      <ul className="grid gap-1.5 text-table">
        {rows.map((row) => (
          <li key={row.key} className="flex items-center gap-3">
            <BoxBar stats={row} domain={domain} label={say(row.key)} />
            <SignedValue value={row.median} as="ratio" />
          </li>
        ))}
      </ul>
    </Case>
  );
}
