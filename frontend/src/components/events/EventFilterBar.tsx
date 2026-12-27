import { useTranslation } from "react-i18next";
import { LoaderCircle } from "lucide-react";
import {
  MAX_YEARS, SESSIONS, sessionLabel, type EventAnalysis, type EventFilters, type EventKind,
} from "@/lib/events";
import { wholeNumber } from "@/components/ui/draft-input";
import { FilterRow } from "@/components/ui/filter-row";
import { InfoTip } from "@/components/ui/info";
import { NumberInput } from "@/components/ui/input";
import { Segmented } from "@/components/ui/segmented";
import { Select } from "@/components/ui/select";
import { Checkbox } from "@/components/ui/switch";

const QUARTERS = [0, 1, 2, 3, 4] as const;
const NONE = { q: null, years: null, session: null, direction: null, macro: null };

/** Which events count: a change is kept in the link, and the server computes the result again. */
export function EventFilterBar({ kind, analysis, filters, update, fetching }: {
  kind: EventKind; analysis: EventAnalysis; filters: EventFilters;
  update: (changes: Record<string, string | null>) => void; fetching: boolean;
}) {
  const { t } = useTranslation();
  const { quarter, recent_years: years, session, direction, exclude_macro: calm } = filters;
  const sessions = analysis.tickers.find((item) => item.result)?.result?.macro_sessions ?? 2;
  return (
    <div data-event-filters aria-busy={fetching}>
      <FilterRow label={t("ui.events.filter.title")}
        primary={kind === "earnings" && (
          <Segmented label={t("ui.events.filter.quarter")} value={String(quarter ?? 0)}
            options={QUARTERS.map((q) => ({ value: String(q), label: q ? `Q${q}` : t("ui.events.filter.all") }))}
            onValue={(q) => update({ q: q === "0" ? null : q })} />
        )}
        facets={<>
          <label className="inline-flex items-center gap-2 text-table text-muted-foreground">
            {t("ui.events.filter.years")}
            <NumberInput type="number" min={1} max={MAX_YEARS} placeholder={t("ui.events.filter.all")} value={years ?? ""} className="w-20"
              accepts={(value) => !value || wholeNumber(value, 1, MAX_YEARS)}
              onValue={(value) => update({ years: value || null })} />
          </label>
          <Select aria-label={t("ui.events.filter.session_label")} value={session ?? ""}
            options={[{ value: "", label: t("ui.events.filter.session") },
              ...SESSIONS.map((value) => ({ value: value as string, label: sessionLabel(value) }))]}
            onValue={(value) => update({ session: value || null })} />
          <Select aria-label={t("ui.events.filter.direction_label")} value={direction ?? ""}
            options={(["", "up", "down"] as const).map((value) =>
              ({ value: value as string, label: t(`ui.events.filter.${value || "direction"}`) }))}
            onValue={(value) => update({ direction: value || null })} />
          <span className="inline-flex items-center gap-1.5">
            <Checkbox checked={!!calm} onChecked={(on) => update({ macro: on ? "exclude" : null })}>
              {t("ui.events.macro.exclude")}
            </Checkbox>
            <InfoTip>{t("ui.events.macro.tip", { sessions })}</InfoTip>
          </span>
        </>}
        onReset={quarter || years || session || direction || calm ? () => update(NONE) : undefined}
        end={<>
          {fetching && <LoaderCircle className="size-3.5 motion-safe:animate-spin" aria-hidden />}
          <span role="status" className="tabular-nums">
            {t("ui.events.filter.count", { count: analysis.filtered_event_count, total: analysis.event_count })}
            {calm && ` · ${t("ui.events.macro.excluded", { count: analysis.macro_excluded })}`}
          </span>
        </>} />
    </div>
  );
}
