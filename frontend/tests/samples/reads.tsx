// Samples for tests/checkReads.test.mjs, never built into the page. A line that breaks a rule ends
// with ``// expect: <rule>``; every other line must pass.
import { useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { createColumnHelper, getCoreRowModel, getSortedRowModel, useReactTable } from "@tanstack/react-table";
import { keepPreviousData, useMutation, useQueries, useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";
import { ErrorState } from "@/components/ui/states";
import { Skeleton } from "@/components/ui/skeleton";
import { formatDay } from "@/lib/format";
import { askedFrom, stillAt } from "@/lib/askedFrom";
import { keepAcross } from "@/lib/keepRead";
import { useLink } from "@/lib/link";
import { sortNumber } from "@/lib/tableSort";

type Row = { name: string; gain: number | null; made_at: string };
const read = async (code: string): Promise<Row[]> => [{ name: code, gain: null, made_at: "" }];

export function useKept(code: string, span: string) {
  const queryKey = ["bars", code, span];
  useQuery({ queryKey, queryFn: () => read(code), placeholderData: keepAcross(queryKey, 2) });
  useQuery({ queryKey, queryFn: () => read(code), placeholderData: keepPreviousData }); // expect: kept-read
  return useQuery({ queryKey, queryFn: () => read(code),
    placeholderData: (previous) => previous }); // expect: kept-read
}

export function Failures({ code }: { code: string }) {
  const rows = useKept(code, "1d");
  const { data } = rows;
  if (rows.isError) return <p>{rows.error.message}</p>; // expect: failure-hides-content
  if (rows.error && !data) return <p>{rows.error.message}</p>;
  return <div>
    {rows.error ? <ErrorState error={rows.error} /> : <p>{data?.length}</p>} {/* expect: failure-hides-content */}
    {rows.error ? <ErrorState error={rows.error} /> : null}
    {code && !rows.error && ( // expect: failure-hides-content
      <p>{data?.length}</p>)}
    {!rows.error && rows.isPending && (<Skeleton />)}
    {!data ? rows.error ? <ErrorState error={rows.error} /> : <Skeleton /> : <p>{data.length}</p>}
  </div>;
}

export function Waits({ code, given }: { code: string; given: UseQueryResult<Row[], Error> }) { // expect: unsaid-read
  const pending = useKept(code, "1d"); // expect: unsaid-read
  const waiting = useKept(code, "1w");
  const said = useKept(code, "1m");
  const elsewhere = useKept(code, "2y");
  const [first] = [elsewhere.data?.[0]];
  const begun = elsewhere.data?.[0];
  const extra = useKept(code, "1y");
  // read-ok: the page above says it.
  const known = useKept(code, "5y");
  const many = useQueries({ queries: [code].map((one) => ({ queryKey: ["one", one], queryFn: () => read(one) })) });
  const failed = many.find((one) => one.error);
  const list = waiting.data ?? null;
  return <div>
    {pending.isPending && <Skeleton />}{pending.data?.length}
    {!list ? <Skeleton /> : list.length} {/* expect: unsaid-read */}
    {given.isPending ? <Skeleton /> : given.data?.length}
    {!said.data ? said.error ? said.error.message : <Skeleton /> : said.data.length}
    {elsewhere.error?.message}{first?.name}
    {begun ? begun.name : [1, 2].map((line) => <Skeleton key={line} />)} {/* expect: unsaid-read */}
    {begun ? begun.name : !elsewhere.error && <Skeleton />}
    {extra.data && <p>{extra.data.length}</p>}
    {known.isPending && <Skeleton />}
    {failed ? failed.error?.message : many.some((one) => one.isPending) && <Skeleton />}
  </div>;
}

export function useOpened(onOpened: (id: string) => void) {
  return useMutation({ mutationFn: read, onSuccess: (rows) => onOpened(rows[0].name) }); // expect: late-answer
}

export function Writes({ code }: { code: string }) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [text, setText] = useState("");
  const [years, setYears] = useState(8);
  const key = ["rows", code];
  const silent = useMutation({ mutationFn: read, // expect: unsaid-write
    onSuccess: (rows) => {
      queryClient.setQueryData(key, rows); // expect: late-key
      queryClient.setQueryData(["rows", rows[0].name], rows);
      navigate("/done"); // expect: late-answer
    } });
  const told = useMutation({ mutationFn: read, onMutate: () => ({ key, from: askedFrom() }),
    onSuccess: (rows, _code, asked) => {
      queryClient.setQueryData(asked.key, rows);
      if (stillAt(asked.from)) navigate("/done");
    } });
  const each = useMutation({ mutationFn: read });
  const leave = async () => {
    await read(code);
    navigate("/left"); // expect: late-answer
  };
  return <form onSubmit={() => told.mutate(text, { onSuccess: () => setText("") })}> {/* expect: late-clear */}
    <input value={text} onChange={(event) => setText(event.target.value)} />
    <input type="number" value={years} onChange={(event) => setYears(Number(event.target.value))} /> {/* expect: typed-number */}
    <button type="button" onClick={() => silent.mutate(code)}>1</button>
    <button type="button" onClick={() => told.mutate(text, { onSuccess: () => setText((now) => now === text ? "" : now) })}>2</button>
    <button type="button" onClick={() => each.mutate(code, { onError: (error) => window.alert(error.message) })}>3</button>
    <button type="button" onClick={() => void leave()}>{told.error?.message}</button>
    <button type="button" onClick={() => navigate("/now")}>5</button>
  </form>;
}

const column = createColumnHelper<Row>();
export function Sorted({ rows }: { rows: Row[] }) {
  const [params] = useSearchParams();
  const columns = [
    column.accessor("name", {}),
    column.accessor("gain", {}), // expect: missing-sorted
    column.accessor("gain", { id: "unsorted", enableSorting: false }),
    column.accessor((row) => row.gain, { id: "a" }), // expect: missing-sorted
    column.accessor((row) => Number(row.gain ?? NaN), { id: "b" }), // expect: missing-sorted
    column.accessor((row) => row.name || (row.made_at ?? ""), { id: "c" }), // expect: missing-sorted
    column.accessor((row) => sortNumber(row.gain), { id: "d" }),
  ];
  const table = useReactTable({ data: rows, columns, getCoreRowModel: getCoreRowModel(), // expect: missing-sorted
    getSortedRowModel: getSortedRowModel() });
  const best = [...rows].sort((a, b) => Number(b.gain) - (a.gain ?? 0)); // expect: missing-sorted
  const side = params.get("side") as "up" | "down"; // expect: link-value
  const start = new Date(Date.now() - 86_400_000).toISOString().slice(0, 10); // expect: utc-day
  const next = new Date(Date.parse(`${start}T00:00:00Z`) + 86_400_000).toISOString().slice(0, 10);
  return <p title={formatDay(rows[0].made_at)}> {/* expect: utc-day */}
    {side && <b key={next}>{side}</b>}
    {best.length ? <i key={next}>1</i> : <i key={start}>0</i>} {/* expect: same-key */}
    <u key={`u-${next}`}>{best.map((row) => <b key={next}>{row.name}</b>)}</u>
    {table.getRowCount()}{best.length}{side}{formatDay(next)}
  </p>;
}

export function useChoices() {
  const [, navigate] = useSearchParams();
  const [, change] = useLink();
  const [, setParams] = useState(new URLSearchParams());
  const copy = (current: URLSearchParams) => new URLSearchParams(current);
  navigate((previous) => copy(previous), { replace: true }); // expect: stale-search
  navigate(copy); // expect: stale-search
  navigate(() => new URLSearchParams(window.location.search));
  navigate({ order: "transaction" });
  change((current) => copy(current), { replace: true });
  setParams((current) => copy(current));
}
