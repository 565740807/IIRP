import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Check, ClipboardCopy, LoaderCircle, Plus, X } from "lucide-react";
import { copyText } from "@/lib/clipboard";
import { formatDay } from "@/lib/format";
import { readableCase } from "@/lib/insider";
import { tickerKey } from "@/lib/tickerMarks";
import { etDay, useMoveThreshold, useWatchImport, useWatchlist, useWatchToggle } from "@/lib/watchlist";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Details } from "@/components/ui/details";
import { Field } from "@/components/ui/field";
import { IconButton } from "@/components/ui/icon-button";
import { Input, NumberInput, Textarea } from "@/components/ui/input";
import { ReadState } from "@/components/ui/read-state";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ImportOutcome } from "./WatchlistAdd";

type Items = NonNullable<ReturnType<typeof useWatchlist>["data"]>["items"];

/** One code to add, and a pasted list. */
function Add({ empty }: { empty: boolean }) {
  const { t } = useTranslation();
  const toggle = useWatchToggle();
  const pasted = useWatchImport();
  const [code, setCode] = useState("");
  const [addError, setAddError] = useState<string | null>(null);
  const [text, setText] = useState("");
  // A text with words that are not codes stays, to be corrected.
  const clearImported = (invalid: readonly string[]) => { if (!invalid.length) setText((now) => now === text ? "" : now); };
  const add = (event: FormEvent) => {
    event.preventDefault();
    const key = tickerKey(code).replace(/^\$/, "");
    if (!key) return;
    setAddError(null);
    toggle.mutate({ key, watched: true }, {
      // The next code may be typed already.
      onSuccess: () => setCode((now) => now === code ? "" : now),
      onError: (error) => setAddError(error.message),
    });
  };
  return (
    <>
      <form onSubmit={add} className="flex flex-wrap items-center gap-2">
        <Input value={code} onChange={(event) => { setCode(event.target.value); setAddError(null); }}
          placeholder={t("ui.watchlist.settings.add_placeholder")} aria-label={t("ui.watchlist.settings.add_label")}
          aria-invalid={!!addError} maxLength={32} className="w-44 uppercase placeholder:normal-case" />
        <Button type="submit" size="control" variant="outline" disabled={!code.trim() || toggle.isPending}>
          <Plus aria-hidden />{t("ui.watchlist.settings.add")}
        </Button>
        {addError && <p role="alert" className="min-w-0 text-caption text-destructive">{addError}</p>}
      </form>
      <Details key={String(empty)} open={empty} summary={t("ui.watchlist.settings.import_title")}>
        <div className="mt-1 grid gap-2">
          <Textarea value={text} onChange={(event) => setText(event.target.value)} rows={3} maxLength={10_000}
            placeholder={t("ui.watchlist.settings.import_placeholder")} aria-label={t("ui.watchlist.settings.import_title")} />
          <div className="flex flex-wrap items-center gap-2">
            <Button size="control" variant="outline" disabled={!text.trim() || pasted.isPending}
              onClick={() => pasted.mutate(text, { onSuccess: (data) => clearImported(data.invalid) })}>
              {pasted.isPending && <LoaderCircle className="motion-safe:animate-spin" aria-hidden />}
              {t("ui.watchlist.settings.import")}
            </Button>
            <span className="text-caption text-muted-foreground">{t("ui.watchlist.settings.import_hint")}</span>
          </div>
          {pasted.error && <p role="alert" className="text-caption text-destructive">{pasted.error.message}</p>}
          {pasted.data && <ImportOutcome result={pasted.data} />}
        </div>
      </Details>
    </>
  );
}

function List({ items, close }: { items: Items; close?: () => void }) {
  const { t } = useTranslation();
  const toggle = useWatchToggle();
  return (
    <>
      <div className="max-h-96 overflow-y-auto border-t pt-1">
        <Table label={t("ui.watchlist.settings.title")} data-watchlist-table>
          <TableHeader>
            <TableRow>
              <TableHead>{t("ui.watchlist.settings.column.ticker")}</TableHead>
              <TableHead>{t("ui.watchlist.settings.column.company")}</TableHead>
              <TableHead numeric>{t("ui.watchlist.settings.column.added")}</TableHead>
              <TableHead><span className="sr-only">{t("ui.watchlist.settings.remove_column")}</span></TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {items.map((item) => {
              const name = item.name ? readableCase(item.name, item.ticker) : null;
              return (
                <TableRow key={item.ticker}>
                  <TableCell className="font-semibold">{item.ticker}</TableCell>
                  <TableCell>
                    {!name ? <span className="text-muted-foreground">{t(item.local ? "ui.watchlist.settings.no_name" : "ui.watchlist.no_local_data")}</span>
                      : item.issuer_id ? <Link to={`/companies/${item.issuer_id}`} onClick={close} className="hover:underline">{name}</Link>
                      : name}
                  </TableCell>
                  <TableCell numeric className="text-muted-foreground">{formatDay(etDay(item.added_at))}</TableCell>
                  <TableCell className="text-right">
                    <IconButton label={t("ui.watchlist.settings.remove", { ticker: item.ticker })}
                      onClick={() => toggle.mutate({ key: item.ticker, watched: false })}><X /></IconButton>
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </div>
      {toggle.error && <p role="alert" className="text-caption text-destructive">{toggle.error.message}</p>}
    </>
  );
}

/**
 * Settings → Watchlist: the watched codes with their local names and the day each
 * was added; add one, remove any, paste many, or copy them all. Nothing here goes
 * online: a code without local data is kept and says so.
 */
export function WatchlistSection({ close }: { close?: () => void }) {
  const { t } = useTranslation();
  const list = useWatchlist();
  const [copied, setCopied] = useState(false);
  const items = list.data?.items ?? [];
  const copy = async (place: HTMLElement) => {
    if (!await copyText(items.map((item) => item.ticker).join(", "), place)) return;
    setCopied(true);
    window.setTimeout(() => setCopied(false), 2000);
  };
  return (
    <>
      <Card title={t("ui.watchlist.settings.title")} info={t("ui.watchlist.settings.rule")}
        note={list.data && t("ui.watchlist.settings.count", { count: items.length, limit: list.data.limit })}
        actions={
          <Button size="control" variant="ghost" disabled={!items.length} onClick={(event) => void copy(event.currentTarget.parentElement!)}>
            {copied ? <Check className="text-ok" aria-hidden /> : <ClipboardCopy aria-hidden />}
            {t(copied ? "ui.watchlist.settings.copied" : "ui.watchlist.settings.copy")}
          </Button>
        }>
        <div className="grid min-w-0 gap-2" data-watchlist-settings>
          <Add empty={!!list.data && !items.length} />
          <ReadState read={list} skeleton="list" empty={(data) => !data.items.length && { title: t("ui.watchlist.settings.empty") }}>
            {(data) => <List items={data.items} close={close} />}
          </ReadState>
        </div>
      </Card>
      {list.data && <MoveThreshold saved={list.data.move_threshold} />}
    </>
  );
}

/** The big-move threshold of the side panel's marks; the server checks the range. */
function MoveThreshold({ saved }: { saved: number }) {
  const { t } = useTranslation();
  const save = useMoveThreshold();
  const [value, setValue] = useState(String(saved));
  const changed = Number(value) !== saved;
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (changed) save.mutate(Number(value), { onSuccess: (data) => setValue(String(data.move_threshold)) });
  };
  return (
    <Card title={t("ui.watchlist.settings.threshold")} info={t("ui.watchlist.settings.threshold_tip")}>
      <form onSubmit={submit} data-move-threshold>
        <Field name={t("ui.watchlist.settings.threshold_label")} error={save.error?.message}>
          <NumberInput unit="%" value={value} accepts={(next) => /^\d+(\.\d+)?$/.test(next)}
            onValue={(next) => { setValue(next); save.reset(); }} />
          <Button type="submit" size="control" variant="outline" disabled={!changed || save.isPending}>
            {save.isPending && <LoaderCircle className="motion-safe:animate-spin" aria-hidden />}
            {t("ui.watchlist.settings.threshold_save")}
          </Button>
          {save.isSuccess && !changed && (
            <span role="status" className="inline-flex items-center gap-1 text-caption text-muted-foreground">
              <Check className="size-3.5 text-ok" aria-hidden />{t("ui.watchlist.settings.threshold_saved")}
            </span>
          )}
        </Field>
      </form>
    </Card>
  );
}
