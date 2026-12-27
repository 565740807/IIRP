import { useMemo, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { UseQueryResult } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Chip } from "@/components/ui/chip";
import { DataList, type ListColumn } from "@/components/ui/data-list";
import { FilterRow } from "@/components/ui/filter-row";
import { useListColumns } from "@/components/ui/list-columns";
import { ReadState } from "@/components/ui/read-state";
import { Checkbox } from "@/components/ui/switch";
import {
  gapFilters, gapLabel, gapTone, shownGaps, symbolTag, type Gap, type GapFilter, type GapStatus,
} from "@/lib/supplement";
import type { Schemas } from "@/lib/api-client";
import { Status, StepTitle, amount } from "./parts";

/** For fingers the box takes the whole of its narrow column. */
const PICK = "touch-input:min-w-control touch-input:justify-center";

export type Filter = { status: string; label: string; count: number; on: boolean };

/**
 * ① A list the server judged, each item ticked or not, with one filter per status and the
 * server's count. The kind gives the columns; the ticks are the first one.
 */
export function Choices<T extends { id: string }>({ name, title, rule, facets, notice, query, listed, filters, onFilter,
  selection, onSelection, columns: own, choose, open, empty }: {
  /** The columns are remembered by it. */
  name: string;
  title: string;
  rule: ReactNode;
  facets?: ReactNode;
  notice?: ReactNode;
  query: UseQueryResult<unknown>;
  /** Kept between renders. */
  listed: readonly T[];
  filters: Filter[] | null;
  onFilter: (status: string) => void;
  selection: ReadonlySet<string>;
  onSelection: (selection: Set<string>) => void;
  /** Kept between renders. */
  columns: readonly ListColumn<T>[];
  /** What ticking an item is called. */
  choose: (item: T) => string;
  /** Whether an item is still open: the others are gray until ticked. */
  open: (item: T) => boolean;
  empty: string;
}) {
  const { t } = useTranslation();
  const ticked = listed.filter((item) => selection.has(item.id)).length;
  const toggle = (ids: string[], on: boolean) => {
    const next = new Set(selection);
    for (const id of ids) {
      if (on) next.add(id);
      else next.delete(id);
    }
    onSelection(next);
  };
  const all = useMemo((): ListColumn<T>[] => [
    { id: "pick", min: 44, grow: 0, label: t("ui.supplement.gaps.all"),
      head: <Checkbox className={PICK} aria-label={t("ui.supplement.gaps.all")} checked={listed.length > 0 && ticked === listed.length}
        some={ticked > 0} onChecked={(on) => toggle(listed.map((item) => item.id), on)} />,
      cell: (item) => <Checkbox className={PICK} aria-label={choose(item)} checked={selection.has(item.id)}
        onChecked={(on) => toggle([item.id], on)} /> },
    ...own,
  ], [own, listed, selection, t]); // eslint-disable-line react-hooks/exhaustive-deps
  const { columns, settings } = useListColumns(name, all, true);
  return (
    <Card title={<StepTitle step={1}>{title}</StepTitle>} info={rule}>
      <div className="grid min-w-0 gap-2.5">
        {filters && (
          <FilterRow label={t("ui.supplement.gaps.filter")} end={settings}
            facets={<>
              {filters.map((filter) => (
                <Chip key={filter.status} data-status-filter={filter.status} label={filter.label} count={filter.count}
                  pressed={filter.on} onClick={() => onFilter(filter.status)} />
              ))}
              {facets}
            </>} />
        )}
        {notice}
        <ReadState read={query} skeleton="list">
          {() => <DataList label={title} rows={listed} rowId={idOf} columns={columns} dense height="fit" className="max-h-96"
            rowClass={(item) => (!open(item) && !selection.has(item.id) ? "text-muted-foreground" : undefined)}
            empty={<p className="py-6 text-center text-body text-muted-foreground">{empty}</p>} />}
        </ReadState>
      </div>
    </Card>
  );
}
const idOf = (item: { id: string }) => item.id;

/** A date with the amount paid then. */
function Paid({ day, value }: { day: string; value: number | null | undefined }) {
  return <>{day} <span className="ml-1 text-caption text-muted-foreground">{amount(value)}</span></>;
}

/** ① The gaps the server found in the saved Yahoo dividends, each one ticked or not. */
export function GapList({ gaps, shown, onShown, selection, onSelection, onShowAll }: {
  gaps: UseQueryResult<Schemas["DividendGapsOutput"]>;
  shown: GapStatus[];
  onShown: (shown: GapStatus[]) => void;
  selection: ReadonlySet<string>;
  onSelection: (selection: Set<string>) => void;
  onShowAll: () => void;
}) {
  const { t } = useTranslation();
  const { data } = gaps;
  const listed = useMemo(() => data ? shownGaps(data.gaps, shown) : [], [data, shown]);
  const columns = useMemo((): ListColumn<Gap>[] => [
    { id: "ticker", head: t("ui.supplement.col.ticker"), min: 64, priority: 0, stay: true,
      cell: (gap) => <span className="font-semibold">{gap.symbol}</span> },
    { id: "company", head: t("ui.supplement.col.company"), min: 120, grow: 2, priority: 4, cell: (gap) => gap.name },
    { id: "after", head: t("ui.supplement.col.after"), min: 136, numeric: true, priority: 1,
      cell: (gap) => <Paid day={gap.after} value={gap.after_amount} /> },
    { id: "before", head: t("ui.supplement.col.before"), min: 136, numeric: true, priority: 2,
      cell: (gap) => <Paid day={gap.before} value={gap.before_amount} /> },
    { id: "cadence", head: t("ui.supplement.col.cadence"), min: 84, numeric: true, priority: 3, cell: (gap) => amount(gap.cadence_days) },
    { id: "missing", head: t("ui.supplement.col.missing"), min: 60, numeric: true, priority: 0,
      cell: (gap) => <span className="font-semibold" title={t("ui.supplement.gaps.expected", {
        dates: gap.expected.join(", "), cadence: amount(gap.cadence_days),
        after: amount(gap.after_amount), before: amount(gap.before_amount),
      })}>{gap.missing}</span> },
    { id: "status", head: t("ui.supplement.col.status"), min: 116, priority: 0,
      cell: (gap) => <Status tone={gapTone(gap.status)}>{t(gapLabel(gap.status))}</Status> },
  ], [t]);
  return (
    <Choices name="supplement.gaps" title={t("ui.supplement.gaps.title")} rule={t("ui.supplement.gaps.rule")} query={gaps}
      notice={data?.filter && <SymbolTag filter={data.filter} onShowAll={onShowAll} />}
      listed={listed} selection={selection} onSelection={onSelection} columns={columns}
      filters={data ? gapFilters(data.summary, shown).map((filter) => ({ ...filter, label: t(gapLabel(filter.status)) })) : null}
      onFilter={(status) => onShown(shown.includes(status as GapStatus) ? shown.filter((item) => item !== status)
        : [...shown, status as GapStatus])}
      choose={(gap) => t("ui.supplement.gaps.choose", { ticker: gap.symbol, after: gap.after })}
      open={(gap) => gap.status === "suspected_missing"} empty={t("ui.supplement.gaps.empty")} />
  );
}

/** The codes a link asked for, with the way back to every gap. */
export function SymbolTag({ filter, onShowAll, without = "ui.supplement.gaps.without_gaps" }: {
  filter: GapFilter; onShowAll: () => void; without?: string;
}) {
  const { t } = useTranslation();
  const tag = symbolTag(filter, t("format.list_separator"));
  return (
    <div data-symbol-filter className="flex min-w-0 flex-wrap items-center gap-x-2 text-table">
      <span className="min-w-0" title={tag.all}>
        {t("ui.supplement.gaps.by_symbols", { codes: tag.codes, count: tag.count })}
      </span>
      {tag.without > 0 && <span className="text-muted-foreground">{t(without, { count: tag.without })}</span>}
      <Button size="control" variant="outline" onClick={onShowAll}>{t("ui.supplement.gaps.show_all")}</Button>
    </div>
  );
}
