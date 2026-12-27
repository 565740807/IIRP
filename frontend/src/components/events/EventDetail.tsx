import { useTranslation } from "react-i18next";
import { benchmarkName, pct } from "@/lib/analysis";
import { fiscalLabel, publicationLabel, WINDOWS, windowLabel, type EventRow } from "@/lib/events";
import { formatDay } from "@/lib/format";
import { ProvisionalTag } from "@/components/analysis/TodayLine";
import { DateSource } from "@/components/events/DateSource";
import { RowContext } from "@/components/events/EventBackground";
import { Change } from "@/components/events/eventColumns";
import { EventKline } from "@/components/events/EventKline";
import type { EventStudy } from "@/components/events/eventStudy";
import { FactList, type Fact } from "@/components/ui/fact-list";
import { InfoTip } from "@/components/ui/info";
import { Checkbox } from "@/components/ui/switch";

const number = (value: number, digits: number) =>
  new Intl.NumberFormat(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(value);

/** One event in full: its candles, its windows, the report against expectations and what is known around it. */
export function EventDetail({ study, row }: { study: EventStudy; row: EventRow }) {
  const { t } = useTranslation();
  const { kind, result, benchmark, sector, chosen, toggle } = study;
  const { earnings, expectations } = row;
  const report = (id: "eps" | "revenue", digits: number): Fact[] => {
    const actual = earnings?.[`${id}_actual`];
    const estimate = earnings?.[`${id}_estimate`];
    if (actual == null && estimate == null) return [];
    const surprise = expectations[`${id}_surprise`];
    return [{ key: id, label: t(`ui.events.detail.${id}`), info: t("ui.events.expect.units"), value: <>
      {t("ui.events.detail.against", { actual: actual == null ? "—" : number(actual, digits), estimate: estimate == null ? "—" : number(estimate, digits) })}
      {surprise != null && <>{" "}<Change value={surprise} /></>}
    </> }];
  };
  const facts: Fact[] = [
    { key: "published", label: t("ui.events.col.date"), value: `${formatDay(row.date, { year: true })} · ${publicationLabel(row)}` },
    { key: "first", label: t("ui.events.window.reaction"), value: formatDay(row.reaction_date, { year: true }),
      info: row.notes.length ? row.notes.map((note) => t(`ui.events.note.${note}`)).join(" · ") : undefined },
    ...WINDOWS.map((key): Fact => {
      const value = row.windows[key];
      return { key, label: windowLabel(key, result.n), value: !value ? null
        : value.status === "pending" ? t("ui.events.pending", { day: formatDay(value.end_date, { year: false }) })
          : value.status === "missing_price" ? t("ui.events.missing_price") : <>
            <Change value={value.value} digits={2} />{value.status === "provisional" && <ProvisionalTag />}
            <span className="block text-caption text-muted-foreground">
              {[benchmark && value.benchmark != null && `${benchmarkName(benchmark)} ${pct(value.benchmark, 2)}`,
                sector && value.sector != null
                  && `${sector} ${pct(value.sector, 2)} · ${t("ui.analysis.sector.col.excess")} ${pct(value.sector_excess, 2)}`].filter(Boolean).join(" · ")}
            </span>
          </> };
    }),
    ...report("eps", 2), ...report("revenue", 0),
    ...(earnings?.guidance ? [{ key: "guidance", label: t("ui.events.expect.guidance"), value: t(`ui.events.group.guidance.${earnings.guidance}`) }] : []),
  ];
  return (
    <div data-event-detail={row.id} className="space-y-3">
      <header className="flex flex-wrap items-start justify-between gap-x-3">
        <div className="min-w-0">
          <h3 className="text-block font-semibold wrap-break-word">{row.name}</h3>
          <p className="text-caption text-muted-foreground">{[row.ticker, fiscalLabel(row)].filter(Boolean).join(" · ")}</p>
        </div>
        <Checkbox checked={chosen.includes(row.id)} onChecked={() => toggle(row.id)}>{t("ui.events.detail.path")}</Checkbox>
      </header>
      <div>
        <EventKline row={row} />
        <p className="text-caption text-muted-foreground">
          {t("ui.events.detail.candles")}
          {" "}<InfoTip>{t(row.context.length ? "ui.events.kline_legend_context" : "ui.events.kline_legend", { n: result.n })}</InfoTip>
        </p>
      </div>
      {kind === "earnings" && <DateSource event={row} />}
      <FactList facts={facts} />
      <RowContext row={row} />
    </div>
  );
}
