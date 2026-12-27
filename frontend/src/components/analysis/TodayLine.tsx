import { useTranslation } from "react-i18next";
import { Hourglass, LoaderCircle } from "lucide-react";
import type { Schemas } from "@/lib/api-client";
import { formatEt } from "@/lib/format";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";

type Today = Schemas["ProvisionalToday"];

/**
 * Whether a study includes today's unfinished session, with the switch to completed
 * sessions only (remembered in this browser). Shown only when today could be included.
 * ``refreshing``: the last read with today stands while a newer quote is on its way.
 * Neutral colors: a provisional value is neither a rise nor a fall.
 */
export function TodayLine({ today, on, onChange, compact = false, refreshing = false }: {
  today: Today | null | undefined; on: boolean; onChange: (on: boolean) => void; compact?: boolean;
  refreshing?: boolean;
}) {
  const { t } = useTranslation();
  if (!today || today.status === "none") return null;
  const time = formatEt(today.quoted_at, { date: false, numeric: true });
  // Switched on, a study read without today is about to be read with it.
  const waiting = on && (today.status === "waiting" || today.status === "excluded");
  const text = !on ? t("ui.today.closed_only")
    : waiting ? t("ui.today.waiting")
    : today.status === "unavailable" ? t(`ui.today.unavailable_${today.reason ?? "no_quote"}`)
    : today.state === "closing" ? t("ui.today.closing") : t("ui.today.intraday", { time });
  return (
    <span data-today-line={!on ? "off" : waiting ? "waiting" : today.status} className={cn(
      "flex min-w-0 items-center gap-2 text-caption text-muted-foreground",
      !compact && "rounded-md border bg-muted/40 px-3 py-1.5")}>
      {(waiting || (on && refreshing)) && <LoaderCircle className="size-3 shrink-0 motion-safe:animate-spin" />}
      <span className="min-w-0 truncate" title={text}>{text}</span>
      <Button size={compact ? "control" : "xs"} variant="outline" className={cn("shrink-0", !compact && "ml-auto")}
        data-today-switch
        onClick={() => onChange(!on)}>
        {on ? t("ui.today.use_closed") : t("ui.today.use_today")}
      </Button>
    </span>
  );
}

/**
 * The same choice as one small button for a card header: a short label, the whole
 * sentence on hover, and a click switches between today included and completed only. It is
 * no taller than the card title beside it, so the card body keeps its height.
 */
export function TodayChip({ today, on, onChange, refreshing = false, control = false }: {
  today: Today | null | undefined; on: boolean; onChange: (on: boolean) => void; refreshing?: boolean;
  /** As high as the controls beside it, in a page's head. */
  control?: boolean;
}) {
  const { t } = useTranslation();
  if (!today || today.status === "none") return null;
  const waiting = on && (today.status === "waiting" || today.status === "excluded");
  const time = formatEt(today.quoted_at, { date: false, numeric: true });
  const label = !on ? t("ui.today.chip_off")
    : waiting ? t("ui.today.chip_waiting")
    : today.status === "unavailable" ? t("ui.today.chip_unavailable")
    : today.state === "closing" ? t("ui.today.chip_closing") : t("ui.today.chip_intraday", { time });
  const sentence = !on ? t("ui.today.closed_only")
    : waiting ? t("ui.today.waiting")
    : today.status === "unavailable" ? t(`ui.today.unavailable_${today.reason ?? "no_quote"}`)
    : today.state === "closing" ? t("ui.today.closing")
    : t("ui.today.intraday", { time });
  return (
    <Button size={control ? "control" : "xs"} variant="outline"
      data-today-line={!on ? "off" : waiting ? "waiting" : today.status} data-today-switch
      className={cn("min-w-0 shrink font-normal text-muted-foreground", !control && "h-5 px-1.5")}
      title={`${sentence} · ${on ? t("ui.today.use_closed") : t("ui.today.use_today")}`}
      onClick={() => onChange(!on)}>
      {(waiting || (on && refreshing)) && <LoaderCircle className="shrink-0 motion-safe:animate-spin" />}
      <span className="min-w-0 truncate">{label}</span>
    </Button>
  );
}

/**
 * A neutral mark beside a value that ends on today's unfinished session: shown, not counted.
 * ``compact``: an icon only, for narrow columns; the word and the note are on hover.
 */
export function ProvisionalTag({ compact = false }: { compact?: boolean }) {
  const { t } = useTranslation();
  if (compact) return (
    <Hourglass data-provisional role="img" aria-label={t("ui.today.tag")}
      className="ml-0.5 size-3 shrink-0 self-center text-muted-foreground" />
  );
  return (
    <span data-provisional title={t("ui.today.tag_tip")}
      className={"ml-1 shrink-0 whitespace-nowrap rounded border px-1 align-middle text-xs"
        + " font-normal text-muted-foreground"}>
      {t("ui.today.tag")}
    </span>
  );
}
