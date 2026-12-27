import { useEffect, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { RotateCcw } from "lucide-react";
import { DEFAULT_RANGE, isDay, sameRange, todayEt, type Range } from "@/lib/insiderPrefs";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { entryStyle } from "@/components/ui/control";
import { DraftInput } from "@/components/ui/draft-input";
import { Input } from "@/components/ui/input";
import { Segmented } from "@/components/ui/segmented";
import { Select } from "@/components/ui/select";

const MODES = ["months", "count", "dates"] as const;
const TEN: Range = { mode: "count", count: 10 };

/** A count that applies when the reader leaves the box or presses Enter: each one is a new read. */
function CountInput({ value, onCommit, max, label }: { value: number; onCommit: (value: number) => void; max: number; label: string }) {
  const [draft, setDraft] = useState(String(value));
  useEffect(() => setDraft(String(value)), [value]);
  const commit = () => {
    const number = Number(draft);
    if (Number.isInteger(number) && number >= 1 && number <= max) onCommit(number);
    else setDraft(String(value));
  };
  return <Input inputMode="numeric" aria-label={label} value={draft} className="w-16 text-center tabular-nums"
    onChange={(event) => setDraft(event.target.value.replace(/\D/g, "").slice(0, 3))}
    onBlur={commit} onKeyDown={(event) => event.key === "Enter" && commit()} />;
}

/**
 * Range of a company/person page: last 6 months (default), last 10
 * trades, a custom number of months or trades, or custom dates.
 */
export function RangeControl({ range, onChange, notice }: {
  range: Range; onChange: (range: Range | null) => void; notice?: ReactNode;
}) {
  const { t } = useTranslation();
  const today = todayEt();
  const preset = sameRange(range, DEFAULT_RANGE) ? "six_months" : sameRange(range, TEN) ? "ten_trades" : "custom";
  const custom = (mode: (typeof MODES)[number]) => {
    if (mode === "months") onChange({ mode, months: range.mode === "months" ? range.months : 12 });
    else if (mode === "count") onChange({ mode, count: range.mode === "count" ? range.count : 50 });
    else onChange({ mode, start: `${Number(today.slice(0, 4)) - 1}${today.slice(4)}`, end: today });
  };
  const day = (end: "start" | "end", value: string, limits: { min?: string; max: string }, accepts: (day: string) => boolean) => (
    <DraftInput type="date" aria-label={t(`ui.range.${end}`)} value={value} {...limits}
      accepts={(text) => isDay(text) && accepts(text)} className={cn(entryStyle, "w-36 tabular-nums")}
      onValue={(text) => range.mode === "dates" && onChange({ ...range, [end]: text })} />
  );
  return (
    <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2 text-table" role="group"
      aria-label={t("ui.range.label")}>
      {/* The notice has its place before it comes, so nothing below moves. */}
      {notice !== undefined && (
        <div className="flex w-full min-w-0 items-center gap-2 sm:contents">
          <span className="text-muted-foreground">{t("ui.range.label")}</span>
          <div className="min-w-0 flex-1 sm:order-1">{notice}</div>
        </div>
      )}
      <Segmented label={t("ui.range.label")} value={preset}
        onValue={(value) => onChange(value === "ten_trades" ? TEN : DEFAULT_RANGE)}
        options={(["six_months", "ten_trades"] as const).map((value) => ({ value, label: t(`ui.range.${value}`) }))} />
      <Select aria-label={t("ui.range.custom")} value={preset === "custom" ? range.mode : ""}
        onValue={(mode) => mode && custom(mode)}
        options={[{ value: "", label: t("ui.range.custom"), disabled: true },
          ...MODES.map((mode) => ({ value: mode, label: t(`ui.range.mode.${mode}`) }))]} />
      {preset === "custom" && range.mode === "months" && (
        <span className="inline-flex items-center gap-1.5">{t("ui.range.last")}
          <CountInput value={range.months} max={120} label={t("ui.range.mode.months")}
            onCommit={(months) => onChange({ mode: "months", months })} />{t("ui.range.months_unit")}</span>
      )}
      {preset === "custom" && range.mode === "count" && (
        <span className="inline-flex items-center gap-1.5">{t("ui.range.last")}
          <CountInput value={range.count} max={500} label={t("ui.range.mode.count")}
            onCommit={(count) => onChange({ mode: "count", count })} />{t("ui.range.trades_unit")}</span>
      )}
      {range.mode === "dates" && (
        <span className="inline-flex max-w-full flex-wrap items-center gap-1.5">
          {day("start", range.start, { max: range.end }, (start) => start <= range.end)}–
          {day("end", range.end, { min: range.start, max: today }, (end) => end >= range.start && end <= today)}
        </span>
      )}
      {preset !== "six_months" && (
        <Button variant="ghost" size="control" onClick={() => onChange(null)} className="text-muted-foreground">
          <RotateCcw className="size-3.5" />{t("ui.range.reset")}
        </Button>
      )}
    </div>
  );
}
