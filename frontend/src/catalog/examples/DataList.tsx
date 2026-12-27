import { useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  DataList, type DataListHandle, type ListColumn, type ListGroups,
} from "@/components/ui/data-list";
import { FilterRow } from "@/components/ui/filter-row";
import { useListColumns } from "@/components/ui/list-columns";
import { PreviewPane, usePreview } from "@/components/ui/preview-pane";
import { EmptyState } from "@/components/ui/states";
import { formatDay, formatMoney, formatSignedPercent } from "@/lib/format";
import { useKeptChoice } from "@/lib/keptChoice";
import { Case, useText } from "../Case";

type Trade = {
  id: string; date: string; company: string; ticker: string; person: string; side: "buy" | "sell";
  amount: number; since: number | null; shares: number;
};

const COMPANIES = 6;
const PEOPLE = 5;

/** Rows of the shape of a day's insider trades; the same ones on every visit. */
function trades(count: number, say: (key: string) => string): Trade[] {
  return Array.from({ length: count }, (_, index) => {
    const mixed = (index * 7919) % 10007;
    return {
      id: `trade-${index}`,
      date: new Date(Date.UTC(2026, 11, 21) - Math.floor(index / 12) * 86_400_000)
        .toISOString().slice(0, 10),
      company: say(`company.${mixed % COMPANIES}`), ticker: `SMP${mixed % 97}`,
      person: say(`person.${mixed % PEOPLE}`), side: mixed % 3 ? "buy" : "sell",
      amount: 10_000 + mixed * 1_357, shares: 100 + mixed * 3,
      since: mixed % 11 ? (mixed % 400) / 10 - 20 : null,
    };
  });
}

function useColumns(say: (key: string) => string) {
  return useMemo((): ListColumn<Trade>[] => [
    { id: "company", head: say("company"), min: 150, grow: 1.6, wrap: true, asc: true, link: true,
      sort: (row) => row.company, cell: (row) => (
        <><strong className="font-semibold">{row.company}</strong>{" "}
          <span className="text-caption text-muted-foreground">{row.ticker}</span></>
      ) },
    { id: "date", head: say("date"), min: 64, grow: 0.5, priority: 1, sort: (row) => row.date,
      cell: (row) => formatDay(row.date) },
    { id: "person", head: say("person"), min: 130, priority: 3, asc: true,
      sort: (row) => row.person, cell: (row) => row.person },
    { id: "side", head: say("side"), min: 56, grow: 0.5, priority: 1,
      cell: (row) => <span className={row.side === "buy" ? "text-up" : "text-down"}>
        {row.side === "buy" ? "▲" : "▼"} {say(row.side)}</span> },
    { id: "amount", head: say("amount"), min: 84, grow: 0.7, priority: 0, numeric: true,
      sort: (row) => row.amount, cell: (row) => formatMoney(row.amount) },
    { id: "since", head: say("since"), info: say("since.info"), min: 84, grow: 0.7, priority: 2, numeric: true,
      sort: (row) => row.since, cell: (row) => formatSignedPercent(row.since) },
    { id: "shares", head: say("shares"), min: 90, grow: 0.7, priority: 4, numeric: true, hidden: true,
      sort: (row) => row.shares, cell: (row) => row.shares.toLocaleString("en-US") },
  ], [say]);
}

/** A list and its preview, side by side from 900px of their own width. */
function WithPreview({ count }: { count: number }) {
  const say = useText("DataList");
  const [rows, setRows] = useState(() => trades(count, say));
  const [chosen, setId] = useKeptChoice("trades");
  const id = chosen ?? rows[0]?.id ?? null;
  const [visible, setVisible] = useState(0);
  const [atTop, setAtTop] = useState(true);
  const handle = useRef<DataListHandle>(null);
  // With &open in the address, as a page that keeps the open preview in its own.
  const [open, setOpen] = useState(() => new URLSearchParams(window.location.search).has("open"));
  const [kept] = useState(open);
  const preview = usePreview(kept ? { open, onOpenChange: setOpen } : {});
  const list = useListColumns("catalog.trades", useColumns(say));
  const arrive = () => setRows((now) => [
    { ...now[0], id: `new-${now.length}`, company: say("arrived") }, ...now]);
  return (
    <div className="@container w-full space-y-3">
      <FilterRow label={say("label")} count={rows.length} end={list.settings} facets={<>
        <Button size="control" variant="secondary" data-arrive onClick={arrive}>{say("arrive")}</Button>
        <Button size="control" variant="secondary" disabled={atTop}
          onClick={() => handle.current?.scrollToTop()}>{say("top")}</Button>
      </>} />
      <div className="grid h-[560px] grid-cols-[minmax(0,1fr)] gap-blocks @min-[900px]:grid-cols-[minmax(0,1fr)_minmax(320px,30%)]"
        data-visible={visible}>
        <DataList label={say("label")} rows={rows} rowId={(row) => row.id} columns={list.columns}
          selected={id} onSelect={setId} onOpen={preview.show} ref={handle} remember="trades"
          onVisible={(ids) => setVisible(ids.length)} onTop={setAtTop}
          entering={(row) => row.id === `new-${rows.length - 1}`}
          href={(row) => `/transactions/${row.id}`} />
        <PreviewPane preview={preview} id={id} label={say("detail")}
          className="hidden @min-[900px]:flex">
          {(shown) => {
            const row = rows.find((one) => one.id === shown);
            return row && <div className="space-y-2 text-body">
              <p className="text-figure font-semibold">{formatMoney(row.amount)}</p>
              <p>{row.company} · {row.person}</p>
              <p className="text-muted-foreground">{row.id}</p>
              <Button size="control">{say("open")}</Button>
            </div>;
          }}
        </PreviewPane>
      </div>
    </div>
  );
}

export default function DataListExample() {
  const say = useText("DataList");
  const columns = useColumns(say);
  const few = useMemo(() => trades(24, say), [say]);
  const groups = useMemo((): ListGroups<Trade> => ({
    of: (row) => row.date,
    folded: (key) => key < "2026-12-21",
    head: (key, { rows, open, toggle }) => (
      <button type="button" aria-expanded={open} onClick={toggle}
        className="min-h-control text-table font-semibold">
        {open ? "−" : "+"} {formatDay(key)} · {rows.length}
      </button>
    ),
    foot: (_, rows) => <span className="text-caption text-muted-foreground">
      {say("sum")} {formatMoney(rows.reduce((sum, { amount }) => sum + amount, 0))}</span>,
  }), [say]);
  const none = <EmptyState compact title={say("none")} reason={say("none.reason")} />;
  return (
    <>
      <Case name={say("many")} wide><WithPreview count={5000} /></Case>
      <Case name={say("groups")} wide className="flex-col items-stretch">
        <DataList label={say("groups")} rows={few} rowId={(row) => row.id} columns={columns} dense
          height="page" groups={groups} href={(row) => `/transactions/${row.id}`} />
      </Case>
      <Case name={say("wide")}>
        <div className="flex h-64 w-full rounded-block bg-card p-2 [--list-ground:var(--card)]">
          <DataList label={say("wide")} rows={few} rowId={(row) => row.id}
            columns={useMemo(() => columns.map((column) => ({ ...column, priority: 0 })), [columns])}
            defaultSort={{ id: "amount", desc: true }} />
        </div>
      </Case>
      <Case name={say("empty")}>
        <div className="flex h-64 w-full">
          <DataList label={say("empty")} rows={NONE} rowId={(row) => row.id} columns={columns}
            empty={none} />
        </div>
      </Case>
    </>
  );
}
const NONE: Trade[] = [];
