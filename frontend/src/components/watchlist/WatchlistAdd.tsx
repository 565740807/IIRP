import { useState, type FormEvent, type KeyboardEvent } from "react";
import { useTranslation } from "react-i18next";
import { LoaderCircle, Plus } from "lucide-react";
import { type Schemas } from "@/lib/api-client";
import { tickerKey } from "@/lib/tickerMarks";
import { useWatchedSet, useWatchImport, useWatchToggle } from "@/lib/watchlist";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { IconButton } from "@/components/ui/icon-button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";

type ImportResult = Schemas["WatchlistImportOutput"];

function ResultLine({ label, codes, tone }: {
  label: string; codes: readonly string[]; tone?: string;
}) {
  const { t } = useTranslation();
  if (!codes.length) return null;
  const shown = codes.slice(0, 12);
  return (
    <p className={cn("text-caption", tone)}>
      <span className="font-medium">{label} {codes.length}</span>
      <span className="text-muted-foreground"> · {shown.join(", ")}
        {codes.length > shown.length
          && t("ui.watchlist.settings.more_codes", { count: codes.length - shown.length })}</span>
    </p>
  );
}

/** The import's outcome: added, already watched, not stock codes, and left out at the limit. */
export function ImportOutcome({ result }: { result: ImportResult }) {
  const { t } = useTranslation();
  const nothing = !result.added.length && !result.existing.length && !result.invalid.length
    && !result.over_limit.length;
  return (
    <div role="status" data-import-result
      className="space-y-0.5 rounded-control bg-muted px-2.5 py-2">
      {nothing && (
        <p className="text-caption text-muted-foreground">{t("ui.watchlist.settings.import_nothing")}</p>
      )}
      <ResultLine label={t("ui.watchlist.settings.import_added")} codes={result.added}
        tone="text-foreground"/>
      <ResultLine label={t("ui.watchlist.settings.import_existing")} codes={result.existing}/>
      <ResultLine label={t("ui.watchlist.settings.import_invalid")} codes={result.invalid}
        tone="text-warn"/>
      <ResultLine label={t("ui.watchlist.settings.import_over_limit", { limit: result.limit })}
        codes={result.over_limit} tone="text-warn"/>
    </div>
  );
}

// The separators the server's import reads (commas, spaces, new lines, semicolons).
const SEVERAL = /[\s,;，；、]/;

/**
 * One box for one code or a pasted list: Enter adds one code (POST /watchlist) or
 * imports a list (POST /watchlist/import), whose outcome stays shown, as does a note
 * when the one code is already watched; Shift+Enter starts a new line. Local only, like
 * every watchlist change.
 */
export function WatchlistAddForm({ added, autoFocus }: {
  added?: () => void; autoFocus?: boolean;
}) {
  const { t } = useTranslation();
  const toggle = useWatchToggle();
  const pasted = useWatchImport();
  const watched = useWatchedSet();
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [existing, setExisting] = useState<string | null>(null);
  const busy = toggle.isPending || pasted.isPending;
  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    const value = text.trim();
    if (!value || busy) return;
    // What was sent only: the next code may be typed already.
    const clear = () => setText((now) => now === text ? "" : now);
    setError(null);
    setExisting(null);
    pasted.reset();
    if (SEVERAL.test(value)) {
      pasted.mutate(value, { onSuccess: (data) => { if (!data.invalid.length) clear(); } });
      return;
    }
    // Sent as typed: the server drops one leading "$" and names the code as typed when it
    // is not a stock code.
    const key = tickerKey(value);
    if (watched.has(key.replace(/^\$/, ""))) {
      setExisting(key.replace(/^\$/, ""));
      return;
    }
    toggle.mutate({ key, watched: true }, {
      onSuccess: () => { clear(); added?.(); },
      onError: (reason) => setError(reason.message),
    });
  };
  const enter = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
    event.preventDefault();
    submit();
  };
  const failure = error ?? pasted.error?.message;
  return (
    <form onSubmit={submit} className="space-y-1.5" data-watchlist-add>
      <div className="flex items-start gap-1.5">
        <textarea
          value={text}
          rows={1}
          maxLength={10_000}
          autoFocus={autoFocus}
          onChange={(event) => {
            setText(event.target.value); setError(null); setExisting(null);
          }}
          onKeyDown={enter}
          placeholder={t("ui.watchlist.rail.add_placeholder")}
          aria-label={t("ui.watchlist.rail.add_label")}
          aria-invalid={!!failure}
          className={cn("min-h-8 min-w-0 flex-1 resize-none rounded-md border bg-card px-2 py-1.5",
            "font-mono text-sm uppercase outline-none focus:border-ring field-sizing-content",
            "max-h-24 placeholder:font-sans placeholder:normal-case")}
        />
        <Button type="submit" size="icon-sm" variant="outline" disabled={!text.trim() || busy}
          aria-label={t("ui.watchlist.rail.add")} title={t("ui.watchlist.rail.add")}>
          {busy
            ? <LoaderCircle className="motion-safe:animate-spin" aria-hidden />
            : <Plus aria-hidden />}
        </Button>
      </div>
      <p className="text-caption text-muted-foreground">{t("ui.watchlist.rail.add_hint")}</p>
      {failure && <p role="alert" className="text-xs text-destructive">{failure}</p>}
      {pasted.data && <ImportOutcome result={pasted.data} />}
      {existing && (
        <div role="status" data-import-result
          className="rounded-control bg-muted px-2.5 py-2">
          <ResultLine label={t("ui.watchlist.settings.import_existing")} codes={[existing]} />
        </div>
      )}
    </form>
  );
}

/** The panel head's "+": the add box in a popover. */
export function WatchlistAddButton() {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <IconButton label={t("ui.watchlist.rail.add_open")} data-watchlist-add-open><Plus /></IconButton>
      </PopoverTrigger>
      <PopoverContent align="start" side="bottom" className="w-72">
        <WatchlistAddForm autoFocus added={() => setOpen(false)} />
      </PopoverContent>
    </Popover>
  );
}
