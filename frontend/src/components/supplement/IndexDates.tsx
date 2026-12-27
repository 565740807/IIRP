import { useMemo, useState } from "react";
import { useQuery, type UseQueryResult } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { client, unwrap, type Schemas } from "@/lib/api-client";
import { formatLocal } from "@/lib/format";
import { cn } from "@/lib/utils";
import {
  CHANGE_STATUSES, DEFAULT_CHANGES_SHOWN, INDEX_ROW_STATES, RULE_TICKS, changeFilters, changeLabel, chosenGaps,
  gapTone, previewTone, rowLabel, rowTone, sameLabel, shownGaps, statusCounts, tickedIds, ticksOf,
  type ChangeQuery, type ChangeStatus, type IndexChange, type IndexPreviewItem, type IndexRow,
  type Ticks,
} from "@/lib/supplement";
import type { PromptLanguage } from "@/components/ai/PromptBox";
import type { ListColumn } from "@/components/ui/data-list";
import { Select } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Choices, SymbolTag } from "./GapList";
import { PromptStep } from "./PromptStep";
import { PasteStep } from "./PasteStep";
import { usePastedAnswer, type PastedText } from "./usePastedAnswer";
import { Notes, PreviewStep, previewRow } from "./Preview";
import { Imports, PAIR, RowActions, SavedRows, useImports, useSupplementRefresh, type ImportTexts } from "./Saved";
import { SourceLink, Status } from "./parts";

type Changes = Schemas["IndexChangesOutput"];
type Preview = Schemas["IndexPreviewOutput"];

/** Every change, or those of an index, action, year or the linked codes; the card shares the first key. */
export function useChanges(query: ChangeQuery, symbols: string | null, enabled = true) {
  const narrowed = symbols || Object.keys(query).length > 0;
  return useQuery({
    queryKey: narrowed ? ["supplement-index-gaps", query, symbols] : ["supplement-index-gaps"],
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/supplements/index_dates/gaps", {
      params: { query: { ...query, ...(symbols ? { symbols } : {}) } }, signal,
    })),
    enabled,
  });
}

/** The index, action and year a list is narrowed to; years are the server's. */
function Narrow({ query, years, onQuery }: { query: ChangeQuery; years: number[]; onQuery: (query: ChangeQuery) => void }) {
  const { t } = useTranslation();
  const set = (field: keyof ChangeQuery, value: string) => {
    const next: ChangeQuery = { ...query };
    if (!value) delete next[field];
    else if (field === "year") next.year = Number(value);
    else Object.assign(next, { [field]: value });
    onQuery(next);
  };
  return <>
    <Select aria-label={t("ui.supplement.index.filter.index")} value={query.index ?? ""} onValue={(value) => set("index", value)}
      options={[{ value: "", label: t("ui.supplement.index.filter.index_all") }, ...(["sp500", "nasdaq100"] as const).map((index) =>
        ({ value: index, label: t(`ui.supplement.index.name.${index}`) }))]} />
    <Select aria-label={t("ui.supplement.index.filter.action")} value={query.action ?? ""} onValue={(value) => set("action", value)}
      options={[{ value: "", label: t("ui.supplement.index.filter.action_all") }, ...(["add", "remove"] as const).map((action) =>
        ({ value: action, label: t(`ui.supplement.index.action.${action}`) }))]} />
    <Select aria-label={t("ui.supplement.index.filter.year")} value={String(query.year ?? "")} onValue={(value) => set("year", value)}
      options={[{ value: "", label: t("ui.supplement.index.filter.year_all") }, ...years.map((year) =>
        ({ value: String(year), label: String(year) }))]} />
  </>;
}

/** ① Every addition and removal of the saved membership, ticked or not. */
function ChangeList({ changes, query, onQuery, shown, onShown, selection, onSelection, onShowAll }: {
  changes: UseQueryResult<Changes>; query: ChangeQuery; onQuery: (query: ChangeQuery) => void;
  shown: ChangeStatus[]; onShown: (shown: ChangeStatus[]) => void; selection: ReadonlySet<string>;
  onSelection: (selection: Set<string>) => void; onShowAll: () => void;
}) {
  const { t } = useTranslation();
  const { data } = changes;
  const listed = useMemo(() => data ? shownGaps(data.gaps, shown) : [], [data, shown]);
  const columns = useMemo((): ListColumn<IndexChange>[] => [
    { id: "ticker", head: t("ui.supplement.col.ticker"), min: 64, priority: 0, stay: true,
      cell: (change) => <span className="font-semibold">{change.ticker}</span> },
    { id: "company", head: t("ui.supplement.col.company"), min: 120, grow: 2, priority: 5, cell: (change) => change.name },
    { id: "index", head: t("ui.supplement.index.col.index"), min: 76, priority: 1, cell: (change) => t(`ui.supplement.index.name.${change.index_name}`) },
    { id: "action", head: t("ui.supplement.index.col.action"), min: 56, priority: 0, cell: (change) => t(`ui.supplement.index.action.${change.action}`) },
    { id: "list_date", head: t("ui.supplement.index.col.list_date"), min: 84, priority: 0, cell: (change) => change.list_date },
    { id: "date_kind", head: t("ui.supplement.index.col.date_kind"), min: 84, priority: 3,
      cell: (change) => <span className="text-muted-foreground">{t(`ui.supplement.index.date_kind.${change.list_date_kind}`)}</span> },
    { id: "announced", head: t("ui.supplement.index.col.announced"), min: 84, priority: 2, cell: (change) => change.announced_on ?? "—" },
    { id: "status", head: t("ui.supplement.col.status"), min: 100, priority: 1,
      cell: (change) => <Status tone={gapTone(change.status)}>{t(changeLabel(change.status))}</Status> },
  ], [t]);
  return (
    <Choices name="supplement.changes" title={t("ui.supplement.index.title")} rule={t("ui.supplement.index.list_rule")} query={changes}
      facets={<Narrow query={query} years={data?.years ?? []} onQuery={onQuery} />}
      notice={data?.filter && <SymbolTag filter={data.filter} onShowAll={onShowAll} without="ui.supplement.index.without_changes" />}
      listed={listed} selection={selection} onSelection={onSelection} columns={columns}
      filters={data ? changeFilters(data.summary, shown).map((filter) => ({ ...filter, label: t(changeLabel(filter.status)) })) : null}
      onFilter={(status) => onShown(shown.includes(status as ChangeStatus) ? shown.filter((item) => item !== status)
        : CHANGE_STATUSES.filter((item) => item === status || shown.includes(item)))}
      choose={(change) => t("ui.supplement.index.choose", { ticker: change.ticker, date: change.list_date,
        action: t(`ui.supplement.index.action.${change.action}`) })}
      open={(change) => change.status === "missing"} empty={t("ui.supplement.index.empty")} />
  );
}

function PreviewRow({ item }: { item: IndexPreviewItem }) {
  const { t } = useTranslation();
  const date = "whitespace-nowrap tabular-nums";
  return (
    <TableRow data-preview={item.status} data-uncertain={item.uncertain || undefined} className={previewRow(item)}>
      <TableCell name data-value className="font-semibold">{item.ticker ?? item.symbol ?? "—"}</TableCell>
      <TableCell><Status tone={previewTone(item.status)} struck={item.status === "rejected"} uncertain={item.uncertain}>
        {item.status === "same" ? t(sameLabel("index_dates")) : t(`ui.supplement.preview.${item.status}`)}</Status></TableCell>
      <TableCell data-value className="whitespace-nowrap">{item.index_name ? t(`ui.supplement.index.name.${item.index_name}`) : "—"}</TableCell>
      <TableCell data-value className="whitespace-nowrap">{item.action ? t(`ui.supplement.index.action.${item.action}`) : "—"}</TableCell>
      <TableCell data-value className={cn(date, "font-medium")}>{item.announced_on ?? "—"}</TableCell>
      <TableCell data-value className="whitespace-nowrap">
        {item.announced_session ? t(`ui.supplement.index.session.${item.announced_session}`) : "—"}
      </TableCell>
      <TableCell data-value className={date}>{item.effective_on ?? "—"}</TableCell>
      <TableCell data-value className={date}>
        {item.list_date ?? "—"}
        {item.list_date_kind && (
          <span className="ml-1 text-caption text-muted-foreground">{t(`ui.supplement.index.date_kind.${item.list_date_kind}`)}</span>
        )}
      </TableCell>
      <TableCell data-value className={date}>{item.saved_announced_on ?? "—"}</TableCell>
      <TableCell><SourceLink source={item.source} url={item.url} /></TableCell>
      <TableCell><Notes item={item} replaces={null} /></TableCell>
    </TableRow>
  );
}

/** ④ for index dates: each entry with the change it matched and the saved day. */
function IndexPreview({ preview, onSave, onCancel, saving, error, saved }: {
  preview: Preview | null; onSave: () => void; onCancel: () => void; saving: boolean;
  error: Error | null; saved: string | null;
}) {
  const { t } = useTranslation();
  const counts = preview?.valid ? statusCounts(preview.counts) : [];
  const savable = preview?.valid ? preview.counts.new + preview.counts.conflict : 0;
  return (
    <PreviewStep counts={counts} sameLabel={t(sameLabel("index_dates"))} savable={savable > 0}
      saveLabel={t("ui.supplement.index.save", { count: savable, replaced: preview?.counts.conflict ?? 0 })}
      saveRule={t("ui.supplement.index.save_rule")} onSave={onSave} onCancel={onCancel} checked={!!preview}
      saving={saving} error={error} saved={saved}
      table={preview?.valid ? (
        <Table label={t("ui.supplement.preview.title")}>
          <TableHeader>
            <TableRow>
              <TableHead name>{t("ui.supplement.col.ticker")}</TableHead>
              <TableHead>{t("ui.supplement.col.status")}</TableHead>
              <TableHead>{t("ui.supplement.index.col.index")}</TableHead>
              <TableHead>{t("ui.supplement.index.col.action")}</TableHead>
              <TableHead>{t("ui.supplement.index.col.announced")}</TableHead>
              <TableHead>{t("ui.supplement.index.col.session")}</TableHead>
              <TableHead>{t("ui.supplement.index.col.effective")}</TableHead>
              <TableHead>{t("ui.supplement.index.col.list_date")}</TableHead>
              <TableHead>{t("ui.supplement.index.col.saved")}</TableHead>
              <TableHead>{t("ui.supplement.col.source")}</TableHead>
              <TableHead>{t("ui.supplement.col.note")}</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>{preview.items.map((item) => <PreviewRow key={item.index} item={item} />)}</TableBody>
        </Table>
      ) : null} />
  );
}

const PLACEHOLDER = '{"changes": [{"index": "sp500", "ticker": "…", "action": "add", "announced_on": "YYYY-MM-DD", ' +
  '"announced_session": "post", "effective_on": "YYYY-MM-DD", "source": "…", "url": "https://…"}]}';

/** ①–④ on one screen for the announcement days of index changes. */
export function IndexDates({ changes, query, onQuery, symbols, onShowAll, pasted }: {
  changes: UseQueryResult<Changes>; query: ChangeQuery; onQuery: (query: ChangeQuery) => void;
  symbols: string | null; onShowAll: () => void; pasted: PastedText;
}) {
  const { t, i18n } = useTranslation();
  const refresh = useSupplementRefresh();
  const [shown, setShown] = useState<ChangeStatus[]>(DEFAULT_CHANGES_SHOWN);
  // Ticks belong to one list: another index, action, year or set of codes starts from the rule.
  const list = JSON.stringify([query, symbols]);
  const [ticks, setTicks] = useState<{ list: string; ticks: Ticks } | null>(null);
  const current = ticks?.list === list ? ticks.ticks : RULE_TICKS;
  const [language, setLanguage] = useState<PromptLanguage>(i18n.language === "zh" ? "zh" : "en");
  const all = changes.data?.gaps ?? [];
  const selection = tickedIds(all, current, "missing");
  const setTicked = (ids: Set<string> | null) =>
    setTicks(ids && { list, ticks: ticksOf(all, ids, "missing", current.base) });
  const answer = usePastedAnswer(pasted, {
    check: (text) => unwrap(client.POST("/api/v1/supplements/index_dates/validate", { body: { text } })),
    store: (text) => unwrap(client.POST("/api/v1/supplements/index_dates/imports", { body: { text, language } })),
    message: (result) => t("ui.supplement.index.saved", { count: result.saved, replaced: result.replaced }),
    onSaved: () => { setTicked(null); refresh(); },
  });
  return <>
    <ChangeList changes={changes} query={query} onQuery={onQuery} shown={shown} onShown={setShown}
      selection={selection} onSelection={setTicked} onShowAll={onShowAll} />
    <div className={PAIR}>
      <PromptStep kind="index_dates" language={language} onLanguage={setLanguage}
        choice={{ ...query, ...(symbols ? { symbols } : {}), statuses: shown, ...current }}
        ticked={chosenGaps(all, selection, shown).length > 0}
        fill={(body, signal) => unwrap(client.POST("/api/v1/supplements/index_dates/prompt/filled", { body, signal }))}
        chosenLabel={(filled) => t("ui.supplement.index.prompt.chosen", { count: filled.gaps, symbols: filled.symbols })} />
      <PasteStep {...answer.paste} placeholder={PLACEHOLDER} list="changes" />
    </div>
    <IndexPreview {...answer.preview} />
  </>;
}

function IndexRows() {
  const { t } = useTranslation();
  const rows = useQuery({
    queryKey: ["supplement-index-rows"],
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/supplements/index_dates/rows", { signal })),
  });
  const columns = useMemo((): ListColumn<IndexRow>[] => [
    { id: "ticker", head: t("ui.supplement.col.ticker"), min: 60, cell: (row) => <span className="font-semibold">{row.ticker}</span> },
    { id: "status", head: t("ui.supplement.col.status"), min: 150, priority: 0, wrap: true,
      cell: (row) => <span data-state={row.state}><Status tone={rowTone(row.state)} uncertain={row.uncertain}>{t(rowLabel(row.state))}</Status></span> },
    { id: "index", head: t("ui.supplement.index.col.index"), min: 76, priority: 1, cell: (row) => t(`ui.supplement.index.name.${row.index_name}`) },
    { id: "action", head: t("ui.supplement.index.col.action"), min: 56, priority: 1, cell: (row) => t(`ui.supplement.index.action.${row.action}`) },
    { id: "announced", head: t("ui.supplement.index.col.announced"), min: 84, priority: 0, cell: (row) => row.announced_on },
    { id: "session", head: t("ui.supplement.index.col.session"), min: 64, priority: 4, cell: (row) => t(`ui.supplement.index.session.${row.announced_session}`) },
    { id: "effective", head: t("ui.supplement.index.col.effective"), min: 84, priority: 5, cell: (row) => row.effective_on },
    { id: "list_date", head: t("ui.supplement.index.col.list_date"), min: 84, priority: 5, cell: (row) => row.list_date ?? "—" },
    { id: "source", head: t("ui.supplement.col.source"), min: 110, priority: 2, cell: (row) => <SourceLink source={row.source} url={row.url} /> },
    { id: "note", head: t("ui.supplement.col.note"), min: 110, priority: 3, cell: (row) => row.note },
    { id: "actions", label: t("ui.supplement.col.actions"), head: <span className="sr-only">{t("ui.supplement.col.actions")}</span>,
      min: 136, priority: 0, wrap: true, cell: (row) => <RowActions kind="index_dates" id={row.id} enabled={row.enabled}
        confirm={t("ui.supplement.index.delete_row_confirm", { ticker: row.ticker, date: row.announced_on,
          action: t(`ui.supplement.index.action.${row.action}`) })} /> },
  ], [t]);
  return <SavedRows name="supplement.index_rows" title={t("ui.supplement.index.rows")} query={rows} states={INDEX_ROW_STATES} columns={columns} />;
}

/** Everything saved from the AI's index answers: whole imports and each announcement day. */
export function IndexSaved() {
  const { t } = useTranslation();
  const imports = useImports("index_dates");
  const texts: ImportTexts = {
    language: (item) => t(`ui.supplement.index.language_${item.language === "en" ? "en" : "zh"}`),
    rows: (item) => t("ui.supplement.index.import_rows", { rows: item.rows.index_announcement ?? 0 }),
    body: (item) => t("ui.supplement.index.delete_body", {
      time: formatLocal(item.created_at), rows: item.rows.index_announcement ?? 0,
    }),
  };
  return <>
    <Imports kind="index_dates" imports={imports} texts={texts} />
    <IndexRows />
  </>;
}
