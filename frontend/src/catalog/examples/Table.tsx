import { SignedValue } from "@/components/ui/signed-value";
import {
  Table, TableBody, TableCell, TableFooter, TableHead, TableHeader, TableRow,
} from "@/components/ui/table";
import { Case, useText } from "../Case";

const ROWS = [
  { key: "d5", count: 128, average: 1.24, median: 0.61, best: 18.4, worst: -12.7 },
  { key: "d20", count: 126, average: 2.87, median: -0.35, best: 41.02, worst: -28.9 },
  { key: "long", count: 98, average: 0, median: null, best: 120.5, worst: -44.16 },
];
const FIGURES = ["average", "median", "best", "worst"] as const;

function Returns({ ground }: { ground: "card" | "page" }) {
  const say = useText("Table");
  return (
    <Table label={say("label")} ground={ground}>
      <TableHeader>
        <TableRow>
          <TableHead name>{say("held")}</TableHead>
          <TableHead numeric>{say("count")}</TableHead>
          {FIGURES.map((key) => <TableHead key={key} numeric>{say(key)}</TableHead>)}
        </TableRow>
      </TableHeader>
      <TableBody>
        {ROWS.map((row) => (
          <TableRow key={row.key} current={row.key === "d20"}>
            <TableCell name>{say(row.key)}</TableCell>
            <TableCell numeric>{row.count}</TableCell>
            {FIGURES.map((key) => (
              <TableCell key={key} numeric><SignedValue value={row[key]} /></TableCell>
            ))}
          </TableRow>
        ))}
      </TableBody>
      <TableFooter>
        <TableRow>
          <TableCell name>{say("total")}</TableCell>
          <TableCell numeric>352</TableCell>
          <TableCell colSpan={FIGURES.length} />
        </TableRow>
      </TableFooter>
    </Table>
  );
}

export default function Tables() {
  const say = useText("Table");
  return (
    <>
      <Case name={say("card")} className="block">
        <div className="rounded-block bg-card px-block-x py-block-y"><Returns ground="card" /></div>
      </Case>
      <Case name={say("narrow")} className="block max-w-72"><Returns ground="page" /></Case>
    </>
  );
}
