import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Building2, Globe, LoaderCircle, Search, User } from "lucide-react";
import { tm } from "@/i18n";
import { useGuest, useMaySave } from "@/lib/access";
import { client, unwrap, type Schemas } from "@/lib/api-client";
import { askedFrom, stillAt } from "@/lib/askedFrom";
import { formatDay } from "@/lib/format";
import { filedTicker, readableCase } from "@/lib/insider";
import { keepAcross } from "@/lib/keepRead";
import { menuTarget } from "@/lib/menuKeys";
import { sourceContext } from "@/lib/navigation";
import { clearRecent, readRecent } from "@/lib/recent";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { InfoTip } from "@/components/ui/info";
import { Input } from "@/components/ui/input";
import { Popover, PopoverAnchor, PopoverContent } from "@/components/ui/popover";
import { Tag } from "@/components/ui/tag";
import { IndexMarks } from "./IndexMarks";

type Candidate = Schemas["LookupCandidate"];
type Kind = "company" | "person";

const pageOf = (kind: Kind, id: string) => `/${kind === "company" ? "companies" : "people"}/${id}`;
const ROW = cn("flex min-h-control w-full items-center gap-2.5 rounded-md px-2 py-1 text-left text-table",
  "transition-colors duration-press hover:bg-accent focus-visible:bg-accent focus-visible:outline-none",
  "disabled:opacity-60");

function useDebounced(value: string, delay = 250) {
  const [current, setCurrent] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setCurrent(value), delay);
    return () => window.clearTimeout(timer);
  }, [value, delay]);
  return current;
}

/** One company or person: the name with its code and marks, and a gray note under it. */
function Found({ kind, name, codes = [], codeTitle, indexes, note, end }: {
  kind: Kind; name: string; codes?: readonly string[]; codeTitle?: string; indexes?: readonly string[]; note?: ReactNode; end?: ReactNode;
}) {
  const Icon = kind === "company" ? Building2 : User;
  return <>
    <Icon className="size-4 shrink-0 text-muted-foreground" aria-hidden />
    <span className="min-w-0 flex-1">
      <span className="flex min-w-0 items-center gap-1.5">
        <span className="min-w-0 truncate font-medium" title={name}>{name}</span>
        {codes.map((code) => <span key={code} title={codeTitle}
          className="shrink-0 text-caption text-muted-foreground tabular-nums">{code}</span>)}
        <IndexMarks indexes={indexes} />
      </span>
      {note && <span className="block truncate text-caption text-muted-foreground tabular-nums">{note}</span>}
    </span>
    {end && <span className="inline-flex shrink-0 items-center gap-1.5 text-caption text-muted-foreground">{end}</span>}
  </>;
}

function Part({ title, note, end, children }: { title: string; note?: string; end?: ReactNode; children: ReactNode }) {
  return (
    <section aria-label={title} className="[&+&]:mt-1 [&+&]:border-t [&+&]:pt-1">
      <header className="flex min-h-control items-center gap-2 px-2">
        <h2 className="text-table font-semibold">{title}</h2>
        {note && <span className="min-w-0 text-caption text-muted-foreground">{note}</span>}
        {end && <span className="ml-auto inline-flex shrink-0 items-center gap-1.5 text-caption text-muted-foreground">{end}</span>}
      </header>
      {children}
    </section>
  );
}

const Said = ({ error = false, children }: { error?: boolean; children: ReactNode }) =>
  <p role={error ? "alert" : undefined} className={cn("px-2 py-1.5 text-table", error ? "text-destructive" : "text-muted-foreground")}>{children}</p>;

const DONE = ["SUCCEEDED", "FAILED", "CANCELLED", "PARTIAL"];

/** SEC candidates: choosing one fetches that entity's last six months of filings, then opens its page. */
function SecResults({ query }: { query: string }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const location = useLocation();
  const start = useMutation({
    mutationFn: () => unwrap(client.POST("/api/v1/insider/lookup", { body: { query } })),
  });
  const jobId = start.data?.job_id;
  const status = useQuery({
    queryKey: ["insider-lookup", jobId],
    queryFn: () => unwrap(client.GET("/api/v1/insider/lookup/{job_id}", { params: { path: { job_id: jobId! } } })),
    enabled: !!jobId,
    initialData: start.data,
    refetchInterval: (state) => (DONE.includes(state.state.data?.status ?? "") ? false : 1000),
  });
  const fetch = useMutation({
    mutationFn: (candidate: Candidate) =>
      unwrap(client.POST("/api/v1/insider/fetch", { body: { cik: candidate.cik, kind: candidate.kind, name: candidate.name } }))
        .then((result) => ({ result, candidate })),
    onMutate: askedFrom,
    onSuccess: ({ result, candidate }, _candidate, from) => {
      if (stillAt(from))
        navigate(pageOf(candidate.kind === "company" ? "company" : "person", candidate.cik), {
          state: { ...sourceContext(location), fetchBatch: result.batch_id, name: candidate.name },
        });
    },
  });
  useEffect(() => {
    start.reset();
    if (query) start.mutate();
    // Each submitted query starts (or reuses) one lookup.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query]);
  const data = status.data;
  const done = data?.status === "SUCCEEDED";
  const failed = !done && DONE.includes(data?.status ?? "");
  const error = start.error ?? status.error;
  return (
    <Part title={t("ui.lookup.sec_title")} note={t("ui.lookup.sec_hint")} end={!done && !failed && !error && <>
      <LoaderCircle className="size-3.5 motion-safe:animate-spin" aria-hidden />{t("ui.lookup.sec_searching")}</>}>
      {error && <Said error>{error.message}</Said>}
      {failed && <Said error>{tm(data?.error) || t("ui.lookup.sec_failed")}</Said>}
      {done && !data.candidates.length && <Said>{t("ui.lookup.sec_none", { query })}</Said>}
      {done && data.candidates.map((candidate) => (
        // ui-ok: a row of results that starts a fetch, among rows that are links.
        <button key={candidate.cik} type="button" data-lookup-row disabled={fetch.isPending}
          onClick={() => fetch.mutate(candidate)} className={ROW}>
          <Found kind={candidate.kind === "company" ? "company" : "person"} name={readableCase(candidate.name)}
            codes={candidate.tickers.slice(0, 3)} indexes={candidate.indexes} note={`CIK ${Number(candidate.cik)}`}
            end={<>
              {candidate.local && <Tag>{t("ui.lookup.saved")}</Tag>}
              {fetch.isPending && fetch.variables?.cik === candidate.cik
                ? <LoaderCircle className="size-3.5 motion-safe:animate-spin" aria-hidden /> : t("ui.lookup.fetch_six_months")}
            </>} />
        </button>
      ))}
      {fetch.error && <Said error>{fetch.error.message}</Said>}
    </Part>
  );
}

/** Companies and insiders opened recently in this browser; can be cleared. */
function RecentlyViewed({ close }: { close: () => void }) {
  const { t } = useTranslation();
  const location = useLocation();
  const [items, setItems] = useState(readRecent);
  if (!items.length) return <Said>{t("ui.lookup.hint")}</Said>;
  return (
    <Part title={t("ui.lookup.recent_title")} note={t("ui.lookup.recent_hint")} end={
      <Button variant="ghost" size="control" onClick={() => { clearRecent(); setItems([]); }}>{t("ui.lookup.recent_clear")}</Button>}>
      {items.map((item) => (
        <Link key={`${item.kind}:${item.id}`} to={pageOf(item.kind, item.id)} state={sourceContext(location)}
          onClick={close} data-lookup-row className={ROW}>
          <Found kind={item.kind} name={readableCase(item.name)} codes={item.ticker ? [item.ticker] : []} />
        </Link>
      ))}
    </Part>
  );
}

/** What is saved here for the words typed: companies, then people. */
function LocalResults({ query, close }: { query: ReturnType<typeof useLocal>; close: () => void }) {
  const { t } = useTranslation();
  const location = useLocation();
  const { local, companies, people, none } = query;
  const last = (day?: string | null) => day ? t("ui.lookup.last_trade", { day: formatDay(day) }) : undefined;
  const row = { state: sourceContext(location), onClick: close, className: ROW, "data-lookup-row": "" };
  return (
    <Part title={t("ui.lookup.local_title")} note={t("ui.lookup.local_hint")}
      end={local.isFetching && <LoaderCircle className="size-3.5 motion-safe:animate-spin" aria-hidden />}>
      {companies.length > 0 && <h3 className="px-2 pt-1 text-caption text-muted-foreground">{t("ui.lookup.companies")}</h3>}
      {companies.map((company) => {
        const filed = company.ticker ? filedTicker(company.ticker, company.issuer_ticker_raw) : undefined;
        const code = company.ticker ?? company.issuer_ticker_raw;
        // A predecessor's code is historical: the result opens the successor's page.
        const successor = company.successor;
        return (
          <Link key={company.cik} to={pageOf("company", successor?.cik ?? company.cik)} {...row}>
            <Found kind="company" name={readableCase(company.name)} codes={code ? [code] : []}
              codeTitle={filed && t("ui.ticker.filed", { raw: filed })} indexes={company.indexes}
              note={successor ? t("ui.lookup.historical", { name: readableCase(successor.name) }) : last(company.last_trade)} />
          </Link>
        );
      })}
      {people.length > 0 && <h3 className="px-2 pt-1 text-caption text-muted-foreground">{t("ui.lookup.people")}</h3>}
      {people.map((person) => (
        <Link key={person.cik} to={pageOf("person", person.cik)} {...row}>
          <Found kind="person" name={readableCase(person.name)} note={last(person.last_trade)} />
        </Link>
      ))}
      {none && <Said>{t("ui.lookup.local_none")}</Said>}
      {local.error && <Said error>{local.error.message}</Said>}
    </Part>
  );
}

function useLocal(term: string) {
  const localKey = ["insider-local", term];
  const local = useQuery({
    queryKey: localKey,
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/insider/lookup", { params: { query: { q: term } }, signal })),
    enabled: term.length > 0,
    placeholderData: keepAcross(localKey, 1),
  });
  const companies = term ? local.data?.companies ?? [] : [];
  const people = term ? local.data?.people ?? [] : [];
  return { local, companies, people,
    none: term.length > 0 && local.isSuccess && local.data.query === term && !companies.length && !people.length };
}

/**
 * Finds a company or an insider by code or name, in the head of the Insider pages. Saved data
 * answers as you type; SEC is searched when nothing saved matches, or on request. What is looked
 * for is kept in the link (?q=, ?sec=), which opens with its results.
 */
export function Lookup({ focus = false }: { focus?: boolean }) {
  const { t } = useTranslation();
  const pathname = useRef(useLocation().pathname).current;
  const [params, setParams] = useSearchParams();
  const [input, setInput] = useState(params.get("q") ?? "");
  const [open, setOpen] = useState(input.trim() !== "");
  const form = useRef<HTMLFormElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const term = useDebounced(input.trim());
  const guest = useGuest();
  // A guest without an identity cannot ask SEC (the server refuses them).
  const maySave = useMaySave();
  const secQuery = maySave ? params.get("sec") ?? "" : "";
  const found = useLocal(term);
  const searchSec = (value: string) => {
    if (window.location.pathname !== pathname) return;
    setParams(() => {
      const next = new URLSearchParams(window.location.search);
      next.set("q", value);
      next.set("sec", value);
      return next;
    }, { replace: true });
  };
  // Nothing saved locally: look the same text up at SEC. A guest asks with the button: each
  // search counts towards their daily limit.
  useEffect(() => {
    if (!guest && found.none && secQuery !== term) searchSec(term);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [found.none, term]);
  useEffect(() => {
    if (window.location.pathname !== pathname) return;
    const queryChanged = term ? params.get("q") !== term : params.has("q");
    const secChanged = params.has("sec") && params.get("sec") !== term;
    if (!queryChanged && !secChanged) return;
    setParams(() => {
      const next = new URLSearchParams(window.location.search);
      if (term) next.set("q", term);
      else next.delete("q");
      if (next.get("sec") && next.get("sec") !== term) next.delete("sec");
      return next;
    }, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [term]);
  // The arrow keys go from the box into the results and through them.
  const move = (event: KeyboardEvent) => {
    const rows = [...(panel.current?.querySelectorAll<HTMLElement>("[data-lookup-row]:not(:disabled)") ?? [])];
    const from = rows.indexOf(document.activeElement as HTMLElement);
    if (from < 0 && event.key !== "ArrowDown") return;
    const target = from < 0 ? 0 : menuTarget(event.key, from, rows.length);
    if (target === null || !rows[target]) return;
    event.preventDefault();
    rows[target].focus();
  };
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverAnchor asChild>
        <form ref={form} role="search" className="flex w-96 max-w-full min-w-0 items-center gap-2" onKeyDown={move}
          onSubmit={(event) => {
            event.preventDefault();
            setOpen(true);
            if (input.trim() && maySave) searchSec(input.trim());
          }}>
          <span className="relative min-w-0 flex-1">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
            <Input autoFocus={focus} value={input} onClick={() => setOpen(true)}
              onChange={(event) => { setInput(event.target.value); setOpen(true); }}
              placeholder={t("ui.lookup.placeholder")} aria-label={t("ui.lookup.placeholder")} className="w-full pr-9 pl-8.5" />
            <InfoTip className="absolute top-1/2 right-2.5 -translate-y-1/2" side="bottom">{t("ui.lookup.hint")}</InfoTip>
          </span>
          {maySave && <Button type="submit" size="control" variant="outline" disabled={!input.trim()}>
            <Globe />{t("ui.lookup.search_sec")}</Button>}
        </form>
      </PopoverAnchor>
      <PopoverContent ref={panel} align="end" data-lookup-results onKeyDown={move}
        onOpenAutoFocus={(event) => event.preventDefault()} onCloseAutoFocus={(event) => event.preventDefault()}
        onInteractOutside={(event) => { if (form.current?.contains(event.target as Node)) event.preventDefault(); }}
        className={cn("max-h-(--radix-popover-content-available-height) w-[28rem] max-w-[calc(100vw-1rem)]",
          "overflow-y-auto rounded-block p-1.5")}>
        {!term && !secQuery ? <RecentlyViewed close={() => setOpen(false)} /> : <>
          {term && <LocalResults query={found} close={() => setOpen(false)} />}
          {secQuery && <SecResults query={secQuery} />}
        </>}
      </PopoverContent>
    </Popover>
  );
}
