import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { ChevronDown, ChevronRight } from "lucide-react";
import { Button } from "@/components/ui/button";
import { DataList, type ListColumn } from "@/components/ui/data-list";
import { useListColumns } from "@/components/ui/list-columns";
import { EmptyState } from "@/components/ui/states";
import { Tag } from "@/components/ui/tag";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { PERIODS, periodRank, type EtfPerformance, type Period, type SectorGroupItem, type SortColumn } from "@/lib/sectors";
import { cn } from "@/lib/utils";
import { insiderColumn, insiderNet, type InsiderSectors } from "./InsiderNet";
import { periodColumns } from "./PeriodChange";
import { FetchMark, SinceNote } from "./SectorNotes";
import { Pick, type ListState } from "./SectorList";

type Coverage = SectorGroupItem["coverage"];

/** Complete / partial / reference / pending, with what the level means in its tip. */
export function CoverageTag({ coverage, same }: { coverage: Coverage; same?: boolean }) {
  const { t } = useTranslation();
  return <>
    <Tooltip>
      <TooltipTrigger asChild>
        <span className="inline-flex cursor-default" data-coverage={coverage}><Tag>{t(`ui.sectors.coverage.${coverage}`)}</Tag></span>
      </TooltipTrigger>
      <TooltipContent className="max-w-xs">{t(`ui.sectors.coverage_rule.${coverage}`)}</TooltipContent>
    </Tooltip>
    {same && <Tag>{t("ui.sectors.same_as_sector")}</Tag>}
  </>;
}

/**
 * Ranked groups first, in the chosen order: a period column follows the backend's rank, which
 * only primaries have; groups without a value follow, and pending groups always come last.
 */
export function sortGroups(items: readonly SectorGroupItem[], sort: SortColumn, desc: boolean, name: (id: string) => string,
  insider: (id: string) => number | undefined = () => undefined) {
  // Every group has companies, priced or not: all of them by the net amount, groups without trades last.
  const by = (value: (item: SectorGroupItem) => number | null | undefined, direction: number) =>
    (a: SectorGroupItem, b: SectorGroupItem) => {
      const left = value(a), right = value(b);
      if (left == null || right == null) return left == null ? (right == null ? 0 : 1) : -1;
      return direction * (left - right);
    };
  if (sort === "insider") return [...items].sort(by((item) => insider(item.id), desc ? -1 : 1));
  const words = (value: (item: SectorGroupItem) => string) => (a: SectorGroupItem, b: SectorGroupItem) =>
    (desc ? -1 : 1) * value(a).localeCompare(value(b));
  const ordered = items.filter((item) => item.periods != null).sort(
    sort === "name" ? words((item) => name(item.id)) : sort === "etf" ? words((item) => item.etf ?? "")
      : by((item) => periodRank(item, sort as Period), desc ? 1 : -1));
  return [...ordered, ...items.filter((item) => item.periods == null)];
}

/** A group, or one of its reference ETFs unfolded under it. */
export type GroupRow = { key: string; group: SectorGroupItem; reference?: EtfPerformance; open: boolean };
/** The group a row belongs to: a reference row is ``group:ETF``. */
export const groupOf = (key: string | null) => key?.split(":")[0] ?? null;

export function useGroupRows({ items, sort, desc, selected, onlySelected, insider }: {
  items: readonly SectorGroupItem[]; sort: SortColumn; desc: boolean; selected: readonly string[];
  onlySelected: boolean; insider: InsiderSectors | undefined;
}) {
  const { t } = useTranslation();
  const [unfolded, setUnfolded] = useState<ReadonlySet<string>>(new Set());
  const rows = useMemo((): GroupRow[] => {
    const totals = new Map((insider?.groups ?? []).map((row) => [row.id, row]));
    return sortGroups(items, sort, desc, (id) => t(`ui.sectors.group.${id}`), (id) => insiderNet(totals.get(id)))
      .flatMap((group) => {
        const references = onlySelected ? group.alternates.filter((row) => selected.includes(row.etf)) : group.alternates;
        const open = onlySelected ? references.length > 0 : unfolded.has(group.id);
        return [{ key: group.id, group, open },
          ...(open ? references.map((reference) => ({ key: `${group.id}:${reference.etf}`, group, reference, open })) : [])];
      });
  }, [t, items, sort, desc, selected, onlySelected, insider, unfolded]);
  const fold = useMemo(() => (id: string) => setUnfolded((now) => {
    const next = new Set(now);
    if (!next.delete(id)) next.add(id);
    return next;
  }), []);
  return { rows, fold };
}

function EtfMark({ row }: { row: { etf?: string | null; fetch?: EtfPerformance["fetch"] | null } }) {
  return <span className="inline-flex items-center gap-1">{row.etf ?? "—"}<FetchMark fetch={row.fetch} /></span>;
}

export function useGroupColumns({ items, historyYears, selected, toggle, onlySelected, showSector, insider, fold }: {
  items: readonly SectorGroupItem[]; historyYears: number; selected: readonly string[]; toggle: (etf: string) => void;
  onlySelected: boolean;
  /** Each group names its sector: the list has those of every sector. */
  showSector: boolean;
  insider: InsiderSectors | undefined; fold: (group: string) => void;
}) {
  const { t } = useTranslation();
  const columns = useMemo((): ListColumn<GroupRow>[] => {
    const totals = new Map((insider?.groups ?? []).map((row) => [row.id, row]));
    const name = (row: GroupRow) => t(`ui.sectors.group.${row.group.id}`);
    const reference = (row: GroupRow, etf: EtfPerformance) => {
      const note = t(`ui.sectors.etf_note.${etf.etf}`, { defaultValue: "" });
      return <span className="flex items-center gap-2.5 pl-6">
        <Pick etf={etf.etf} label={`${name(row)} · ${etf.etf}`} selected={selected} toggle={toggle} />
        <span className="min-w-0 text-caption text-muted-foreground">
          {t("ui.sectors.reference_row")} · <EtfMark row={etf} />{note && <> · {note}</>}
          <span className="block"><SinceNote item={etf} years={historyYears} /></span>
        </span>
      </span>;
    };
    const primary = (row: GroupRow, { group } = row) => <span className="flex items-center gap-2.5">
      {group.etf ? <Pick etf={group.etf} label={name(row)} selected={selected} toggle={toggle} />
        : <span className="w-4.5 shrink-0" />}
      <span className="min-w-0">
        <span className={cn("block", group.etf ? "font-medium" : "text-muted-foreground")}>{name(row)}</span>
        <span className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-caption text-muted-foreground">
          {showSector && <span>{t(`ui.sectors.name.${group.sector}`)} ·</span>}
          <EtfMark row={group} /><CoverageTag coverage={group.coverage} same={group.same_as_sector} />
        </span>
        {group.etf && <SinceNote item={group} years={historyYears} />}
        {group.alternates.length > 0 && !onlySelected && (
          <Button variant="link" size="control" aria-expanded={row.open} data-group-references={group.id}
            onClick={() => fold(group.id)} className="-ml-1 h-auto justify-start gap-0.5 px-0 text-left text-caption font-normal whitespace-normal text-muted-foreground touch-input:h-control">
            {row.open ? <ChevronDown className="size-3" /> : <ChevronRight className="size-3" />}
            {t("ui.sectors.references", { count: group.alternates.length, etfs: group.alternates.map(({ etf }) => etf).join(", ") })}
          </Button>)}
      </span>
    </span>;
    const periods = periodColumns<GroupRow>(t, items, (row) => (row.reference ?? row.group).periods);
    return [
      { id: "name", head: t("ui.sectors.column.group"), min: 210, grow: 2.4, wrap: true, sort: name, asc: true,
        cell: (row) => row.reference ? reference(row, row.reference) : primary(row) },
      { id: "etf", head: t("ui.sectors.column.primary"), min: 64, hidden: true, asc: true, sort: (row) => row.group.etf ?? null,
        cell: (row) => (row.reference ?? row.group).etf ?? "—" },
      // A group without an ETF says so once, in the first period.
      ...periods.map((column) => column.id !== PERIODS[0] ? column : { ...column, cell: (row: GroupRow) =>
        row.group.periods ? column.cell(row) : <span className="text-caption text-muted-foreground">{t("ui.sectors.data_pending")}</span> }),
      insiderColumn<GroupRow>(t, insider, (row) => row.reference ? null
        : { totals: totals.get(row.group.id), group: { sector: row.group.sector } }),
    ];
  }, [t, items, historyYears, selected, toggle, onlySelected, showSector, insider, fold]);
  return useListColumns("sectors.groups", columns);
}

/** The industry groups with their primary ETF, in the server's order of the chosen period. */
export function GroupList({ rows, columns, state }: {
  rows: readonly GroupRow[]; columns: readonly ListColumn<GroupRow>[]; state: ListState;
}) {
  const { t } = useTranslation();
  return <DataList label={t("ui.sectors.level.group")} height="fit" slide serverSorted rows={rows} rowId={(row) => row.key}
    columns={columns} sort={state.sort} onSort={state.setSort} selected={state.chosen} onSelect={state.choose}
    onOpen={state.preview.show} empty={<EmptyState compact title={t("ui.sectors.waiting")} />} />;
}
