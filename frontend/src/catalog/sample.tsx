import { useMemo } from "react";
import { cn } from "@/lib/utils";
import type { ListColumn } from "@/components/ui/data-list";
import { FactList } from "@/components/ui/fact-list";
import { SignedValue } from "@/components/ui/signed-value";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tag } from "@/components/ui/tag";
import { TradeSide } from "@/components/ui/trade-side";
import { formatDay, formatMoney } from "@/lib/format";
import { sessions } from "./chartData";
import { useText } from "./Case";

/** What fills the sample pages: invented numbers, the same on every visit, about nobody. */
const mixed = (index: number) => (index * 7919) % 10007;

export type SampleTrade = {
  id: string; date: string; company: string; person: string; side: "buy" | "sell"; amount: number; since: number;
};

export function useTrades(count: number): SampleTrade[] {
  const say = useText("Pages");
  return useMemo(() => {
    const days = sessions(Math.ceil(count / 12)).reverse();
    return Array.from({ length: count }, (_, index) => {
      const row = mixed(index);
      return { id: `trade-${index}`, date: days[Math.floor(index / 12)], company: say(`company.${row % 6}`),
        person: say(`person.${row % 4}`), side: row % 3 ? "sell" : "buy",
        amount: 90_000 + row * 1357, since: (row % 400) / 4000 - 0.05 };
    });
  }, [count]); // eslint-disable-line react-hooks/exhaustive-deps
}

export function useTradeColumns() {
  const say = useText("Pages");
  return useMemo((): ListColumn<SampleTrade>[] => [
    { id: "date", head: say("date"), min: 64, grow: 0.4, sort: (row) => row.date, cell: (row) => formatDay(row.date) },
    { id: "company", head: say("companyHead"), min: 150, grow: 1.6, priority: 0, wrap: true, link: true, asc: true,
      sort: (row) => row.company, cell: (row) => <b className="font-semibold">{row.company}</b> },
    { id: "person", head: say("person"), min: 130, priority: 3, cell: (row) => row.person },
    { id: "side", head: say("side"), min: 64, grow: 0.5, priority: 1, cell: (row) => <TradeSide side={row.side} /> },
    { id: "amount", head: say("amount"), min: 84, grow: 0.7, priority: 0, numeric: true, sort: (row) => row.amount,
      cell: (row) => formatMoney(row.amount) },
    { id: "since", head: say("since"), min: 72, grow: 0.6, priority: 2, numeric: true, sort: (row) => row.since,
      cell: (row) => <SignedValue value={row.since} as="ratio" /> },
  ], []); // eslint-disable-line react-hooks/exhaustive-deps
}

export function TradeRows({ count }: { count: number }) {
  return (
    <ul className="divide-y">
      {useTrades(count).map((row) => (
        <li key={row.id} className="flex min-h-row-list items-center gap-2.5 text-table">
          <span className="min-w-0 flex-1">
            <b className="block font-semibold">{row.company}</b>
            <span className="block text-caption text-muted-foreground">{row.person}</span>
          </span>
          <TradeSide side={row.side} />
          <b className="w-20 shrink-0 text-right font-semibold tabular-nums">{formatMoney(row.amount)}</b>
        </li>
      ))}
    </ul>
  );
}

export function Changes({ count }: { count: number }) {
  const say = useText("Pages");
  return (
    <ul className="divide-y">
      {Array.from({ length: count }, (_, index) => (
        <li key={index} className="flex items-center gap-3 py-2.5 text-table">
          <b className="w-28 shrink-0 break-words hyphens-auto font-semibold">{say(`company.${index % 6}`)}</b>
          <span className="min-w-0 flex-1">{say("reason")} {index < 3 && <Tag tone="strong">{say("new")}</Tag>}</span>
          <span className="shrink-0 text-right">
            <span className="block tabular-nums">{(141.22 + mixed(index) / 40).toFixed(2)}</span>
            <SignedValue value={(mixed(index) % 40) / 1000 - 0.02} as="ratio" />
          </span>
        </li>
      ))}
    </ul>
  );
}

export function Facts({ rows }: { rows: readonly string[] }) {
  const say = useText("Pages");
  return <FactList facts={rows.map((key, index) => ({ key, label: say(key), value: index * 7 + 17 }))} />;
}

export function Months() {
  const say = useText("Pages");
  return (
    <Table label={say("ranking")}>
      <TableHeader><TableRow>
        <TableHead name>{say("month")}</TableHead><TableHead numeric>{say("median")}</TableHead>
        <TableHead numeric>{say("ups")}</TableHead>
      </TableRow></TableHeader>
      <TableBody>
        {[10, 3, 9, 2, 4, 7, 8, 11, 12, 5, 1, 6].map((month, index) => (
          <TableRow key={month}>
            <TableCell name>{month}</TableCell>
            <TableCell numeric><SignedValue value={0.075 - index / 85} as="ratio" /></TableCell>
            <TableCell numeric>{7 - Math.floor(index / 3)} / 10</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

export function Years() {
  const say = useText("Pages");
  return (
    <Table label={say("details")}>
      <TableHeader><TableRow>
        <TableHead name>{say("year")}</TableHead>
        {["change", "benchmark", "excess", "sectors"].map((key) => <TableHead key={key} numeric>{say(key)}</TableHead>)}
      </TableRow></TableHeader>
      <TableBody>
        {Array.from({ length: 10 }, (_, index) => (
          <TableRow key={index}>
            <TableCell name>{2025 - index}</TableCell>
            {[1, 2, 3, 4].map((part) => (
              <TableCell key={part} numeric><SignedValue value={(mixed(index * 4 + part) % 200) / 1000 - 0.1} as="ratio" /></TableCell>
            ))}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

const TINTS = ["bg-down/30", "bg-down/15", "bg-muted", "bg-up/15", "bg-up/30"];

/** Ten years by twelve months, as a table of shades. */
export function Heat({ years = 10 }: { years?: number }) {
  return (
    <div className="grid flex-1 grid-cols-[34px_repeat(12,minmax(0,1fr))] gap-0.5 text-center text-caption">
      {Array.from({ length: years * 13 }, (_, cell) => {
        const value = (mixed(cell) % 31) - 15;
        return cell % 13 === 0
          ? <span key={cell} className="grid place-items-center text-muted-foreground">{2026 - cell / 13}</span>
          : <span key={cell} className={cn("grid min-h-5 place-items-center rounded-sm tracking-tight",
            TINTS[Math.min(4, Math.max(0, Math.round(value / 6) + 2))])}>{value > 0 ? `+${value}` : value}</span>;
      })}
    </div>
  );
}
