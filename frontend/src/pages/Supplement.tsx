import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useLink } from "@/lib/link";
import { useTranslation } from "react-i18next";
import { client, unwrap } from "@/lib/api-client";
import { useDraft } from "@/lib/drafts";
import {
  DEFAULT_SHOWN, KINDS, RULE_TICKS, changeQuery, chosenGaps, kindOf, linkedSymbols, tickedIds, ticksOf,
  withoutSymbols, type ChangeQuery, type GapStatus, type Kind, type Ticks,
} from "@/lib/supplement";
import { GapList } from "@/components/supplement/GapList";
import { PromptStep } from "@/components/supplement/PromptStep";
import { PasteStep } from "@/components/supplement/PasteStep";
import { DividendPreview } from "@/components/supplement/Preview";
import { PAIR, SavedView, useSupplementRefresh } from "@/components/supplement/Saved";
import { usePastedAnswer, type PastedText } from "@/components/supplement/usePastedAnswer";
import { IndexDates, IndexSaved, useChanges } from "@/components/supplement/IndexDates";
import type { PromptLanguage } from "@/components/ai/PromptBox";
import { SubjectPage } from "@/components/settings/SettingsPage";
import { Card } from "@/components/ui/card";
import { Field } from "@/components/ui/field";
import { Segmented } from "@/components/ui/segmented";
import { Switch } from "@/components/ui/switch";
import { Tag } from "@/components/ui/tag";

type View = "fill" | "saved";
const PLANNED = ["earnings_dates"] as const;
const USE: Record<Kind, string> = { dividends: "ui.supplement.use", index_dates: "ui.supplement.index.use" };
const RULE: Record<Kind, Record<View, string>> = {
  dividends: { fill: "ui.supplement.rule", saved: "ui.supplement.saved.rule" },
  index_dates: { fill: "ui.supplement.index.rule", saved: "ui.supplement.index.saved_rule" },
};

function UseSwitch({ kind }: { kind: Kind }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const key = ["supplement-setting", kind];
  const params = { path: { kind } };
  const setting = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/supplements/{kind}/setting", { params, signal })),
  });
  const save = useMutation({
    mutationFn: (used: boolean) => unwrap(client.PUT("/api/v1/supplements/{kind}/setting", { params, body: { used } })),
    onMutate: () => key,
    onSuccess: (data, _used, key) => {
      queryClient.setQueryData(key, data);
      // Rows are judged with the setting; the gaps count only rows that are used.
      void queryClient.invalidateQueries({ queryKey: ["supplement-rows"] });
      void queryClient.invalidateQueries({ queryKey: ["supplement-gaps"] });
      void queryClient.invalidateQueries({ queryKey: ["supplement-index-rows"] });
    },
  });
  return (
    <Field name={t(USE[kind])} error={(setting.data ? save.error : setting.error)?.message}>
      <Switch checked={!!setting.data?.used} disabled={!setting.data || save.isPending} onChecked={(used) => save.mutate(used)} />
    </Field>
  );
}

/** The kinds, each with its open count, and what is saved; the later kinds are only named. */
function Kinds({ kind, view, onTab, open }: {
  kind: Kind; view: View; onTab: (kind: Kind | null) => void; open: Record<Kind, string | null>;
}) {
  const { t } = useTranslation();
  const name = (item: string) => t(`ui.supplement.kind_tab.${item}`);
  return (
    <Segmented<Kind | "saved" | (typeof PLANNED)[number]> label={t("ui.supplement.kinds")} value={view === "saved" ? "saved" : kind}
      onValue={(value) => onTab(KINDS.find((item) => item === value) ?? null)}
      options={[
        ...KINDS.map((item) => ({ value: item, label: [name(item), open[item]].filter(Boolean).join(" · ") })),
        ...PLANNED.map((item) => ({ value: item, label: `${name(item)} · ${name("planned")}`, disabled: true })),
        { value: "saved", label: name("saved") },
      ]} />
  );
}

/** Which kind's saved rows are shown. */
function SavedKind({ kind, onKind }: { kind: Kind; onKind: (kind: Kind) => void }) {
  const { t } = useTranslation();
  return <Segmented label={t("ui.supplement.saved.kind")} value={kind} onValue={onKind}
    options={KINDS.map((item) => ({ value: item, label: t(`ui.supplement.kind_tab.${item}`) }))} />;
}

const PLACEHOLDER = '{"dividends": [{"ticker": "…", "ex_date": "YYYY-MM-DD", "amount": 0.5, "currency": "USD", ' +
  '"kind": "regular", "source": "…", "url": "https://…"}], "none": []}';

/** ①–④: gaps, the filled prompt, the pasted answer and its preview. */
function Dividends({ gaps, symbols, onShowAll, pasted }: {
  gaps: ReturnType<typeof useGaps>; symbols: string | null; onShowAll: () => void; pasted: PastedText;
}) {
  const { t, i18n } = useTranslation();
  const refresh = useSupplementRefresh();
  const [shown, setShown] = useState<GapStatus[]>(DEFAULT_SHOWN);
  // Ticks belong to one list: another set of linked codes starts again from the rule.
  const [ticks, setTicks] = useState<{ symbols: string | null; ticks: Ticks } | null>(null);
  const current = ticks?.symbols === symbols ? ticks.ticks : RULE_TICKS;
  const [language, setLanguage] = useState<PromptLanguage>(i18n.language === "zh" ? "zh" : "en");
  const all = gaps.data?.gaps ?? [];
  const selection = tickedIds(all, current, "suspected_missing");
  const setTicked = (ids: Set<string> | null) =>
    setTicks(ids && { symbols, ticks: ticksOf(all, ids, "suspected_missing", current.base) });
  const answer = usePastedAnswer(pasted, {
    check: (text) => unwrap(client.POST("/api/v1/supplements/dividends/validate", { body: { text } })),
    store: (text) => unwrap(client.POST("/api/v1/supplements/dividends/imports", { body: { text, language } })),
    message: (result) => t("ui.supplement.preview.saved",
      { count: result.saved, replaced: result.replaced, none: result.none }),
    // The saved gaps change status; the ticks start again from the rule.
    onSaved: () => { setTicked(null); refresh(); },
  });
  return <>
    <GapList gaps={gaps} shown={shown} onShown={setShown} selection={selection} onSelection={setTicked}
      onShowAll={onShowAll} />
    <div className={PAIR}>
      <PromptStep kind="dividends" language={language} onLanguage={setLanguage}
        choice={{ ...(symbols ? { symbols } : {}), statuses: shown, ...current }}
        ticked={chosenGaps(all, selection, shown).length > 0}
        fill={(body, signal) => unwrap(client.POST("/api/v1/supplements/dividends/prompt/filled", { body, signal }))}
        chosenLabel={(filled) => t("ui.supplement.prompt.chosen", { count: filled.symbols, missing: filled.missing })} />
      <PasteStep {...answer.paste} placeholder={PLACEHOLDER} list="dividends" />
    </div>
    <DividendPreview {...answer.preview} />
  </>;
}

/** Every gap, or only those of the linked codes; the data page card shares the first key. */
function useGaps(symbols: string | null, enabled = true) {
  return useQuery({
    queryKey: symbols ? ["supplement-gaps", symbols] : ["supplement-gaps"],
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/supplements/dividends/gaps", {
      params: { query: symbols ? { symbols } : {} }, signal,
    })),
    enabled,
  });
}

export function SupplementPage() {
  const { t } = useTranslation();
  const [params, changeLink] = useLink();
  // The pasted answers stay while the reader looks at another tab, and after a reload.
  const dividendText = useDraft("supplement.dividends");
  const indexText = useDraft("supplement.index_dates");
  const view: View = params.get("view") === "saved" ? "saved" : "fill";
  const kind = kindOf(params);
  const symbols = linkedSymbols(params);
  const query = changeQuery(params);
  const dividendLinked = kind === "dividends" ? symbols : null;
  const gaps = useGaps(dividendLinked);
  const changes = useChanges(kind === "index_dates" ? query : {}, kind === "index_dates" ? symbols : null);
  // The saved view lists every confirmed gap, whichever codes the link named.
  const all = useGaps(null, view === "saved" && kind === "dividends" && !!dividendLinked);
  const update = (change: (search: URLSearchParams) => void, replace = true) => changeLink((current) => {
    const search = new URLSearchParams(current);
    change(search);
    return search;
  }, { replace });
  // A tab keeps the codes; another kind drops the index filters, the saved tab keeps the kind.
  const onTab = (next: Kind | null) => update((search) => {
    if (next === null) {
      search.set("view", "saved");
      return;
    }
    search.delete("view");
    if (next !== kind) for (const field of ["index", "action", "year"]) search.delete(field);
    if (next === "dividends") search.delete("kind");
    else search.set("kind", next);
  });
  const onSavedKind = (next: Kind) => update((search) => {
    if (next === "dividends") search.delete("kind");
    else search.set("kind", next);
  });
  const onQuery = (next: ChangeQuery) => update((search) => {
    for (const field of ["index", "action", "year"] as const) {
      const value = next[field];
      if (value == null) search.delete(field);
      else search.set(field, String(value));
    }
  });
  // A new history entry, so going back returns to the linked codes.
  const onShowAll = () => changeLink(withoutSymbols);
  const missing = changes.data?.summary.by_status.missing?.changes;
  const open: Record<Kind, string | null> = {
    dividends: gaps.data ? t("ui.supplement.kind_tab.open", { count: gaps.data.summary.by_status.suspected_missing?.gaps ?? 0 }) : null,
    index_dates: missing != null ? t("ui.supplement.index.tab_open", { count: missing }) : null,
  };
  return (
    <SubjectPage subject="supplement" wide>
      <Card title={t("ui.supplement.title")} note={<Tag tone="doubt">{t("ui.supplement.unverified")}</Tag>}>
        <div className="grid min-w-0 gap-2.5">
          <div className="flex min-w-0"><Kinds kind={kind} view={view} onTab={onTab} open={open} /></div>
          {view === "saved" && <div className="flex min-w-0"><SavedKind kind={kind} onKind={onSavedKind} /></div>}
          <p className="text-caption text-muted-foreground">{t(RULE[kind][view])}</p>
          <div className="border-t pt-2.5"><UseSwitch key={kind} kind={kind} /></div>
        </div>
      </Card>
      {view === "saved" ? (kind === "index_dates" ? <IndexSaved />
        : <SavedView gaps={(dividendLinked ? all : gaps).data?.gaps ?? []} />)
        : kind === "index_dates"
          ? <IndexDates changes={changes} query={query} onQuery={onQuery} symbols={symbols} onShowAll={onShowAll}
            pasted={indexText} />
          : <Dividends gaps={gaps} symbols={dividendLinked} onShowAll={onShowAll} pasted={dividendText} />}
    </SubjectPage>
  );
}
