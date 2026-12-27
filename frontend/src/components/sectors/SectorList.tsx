import { useMemo, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { DataList, type ListColumn, type ListSort } from "@/components/ui/data-list";
import { useListColumns } from "@/components/ui/list-columns";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/states";
import { Checkbox } from "@/components/ui/switch";
import type { Preview } from "@/components/ui/preview-pane";
import { sortRows } from "@/lib/listRows";
import type { SectorItem } from "@/lib/sectors";
import { insiderColumn, type InsiderSectors } from "./InsiderNet";
import { periodColumns } from "./PeriodChange";
import { SinceNote } from "./SectorNotes";

/** What both lists share: the order kept in the address and the chosen row. */
export type ListState = {
  sort: ListSort;
  setSort: (sort: ListSort | null) => void;
  chosen: string | null;
  choose: (id: string) => void;
  preview: Preview;
};

/** The box that puts an ETF among the ones to analyze. */
export function Pick({ etf, label, selected, toggle, children }: {
  etf: string; label: string; selected: readonly string[]; toggle: (etf: string) => void; children?: ReactNode;
}) {
  const { t } = useTranslation();
  return <Checkbox aria-label={children ? undefined : t("ui.sectors.select_one", { name: label })} data-pick={etf}
    className={children ? undefined : "touch-input:min-w-control touch-input:justify-center"}
    checked={selected.includes(etf)} onChecked={() => toggle(etf)}>{children}</Checkbox>;
}

/** The sectors in the order of the address, and their columns. */
export function useSectorColumns({ items, sort, historyYears, selected, toggle, drill, insider }: {
  items: readonly SectorItem[]; sort: ListSort; historyYears: number; selected: readonly string[]; toggle: (etf: string) => void;
  /** Opens the sector's industry groups. */
  drill: (sector: string) => void;
  insider: InsiderSectors | undefined;
}) {
  const { t, i18n } = useTranslation();
  const columns = useMemo((): ListColumn<SectorItem>[] => {
    const totals = new Map((insider?.sectors ?? []).map((row) => [row.id, row]));
    const name = (item: SectorItem) => t(`ui.sectors.name.${item.id}`);
    return [
      { id: "name", head: t("ui.sectors.column.name"), min: 172, grow: 2, wrap: true, sort: name, asc: true,
        cell: (item) => <span className="flex items-center gap-2.5">
          <Pick etf={item.etf} label={name(item)} selected={selected} toggle={toggle} />
          <span className="min-w-0">
            <span className="block font-medium">{name(item)}</span>
            <span className="flex flex-wrap items-center gap-x-1.5 text-caption text-muted-foreground">
              {item.etf}
              <Button variant="link" size="control" data-sector-drill={item.id} onClick={() => drill(item.id)}
                className="h-auto px-0 text-caption font-normal text-muted-foreground touch-input:h-control">
                {t("ui.sectors.drill", { count: item.groups })} →</Button>
            </span>
            <SinceNote item={item} years={historyYears} />
          </span>
        </span> },
      { id: "etf", head: t("ui.sectors.column.etf"), min: 48, hidden: true, sort: (item) => item.etf, asc: true,
        cell: (item) => item.etf },
      ...periodColumns<SectorItem>(t, items, (item) => item.periods),
      insiderColumn<SectorItem>(t, insider, (item) => ({ totals: totals.get(item.id) })),
    ];
  }, [t, items, historyYears, selected, toggle, drill, insider]);
  const rows = useMemo(() => sortRows(items, columns.find(({ id }) => id === sort.id)?.sort ?? (() => null), sort.desc, i18n.language),
    [items, columns, sort, i18n.language]);
  return { rows, ...useListColumns("sectors.performance", columns) };
}

/** One row per sector with every period; the order is in the address, the numbers are the server's. */
export function SectorList({ items, columns, state }: {
  items: readonly SectorItem[]; columns: readonly ListColumn<SectorItem>[]; state: ListState;
}) {
  const { t } = useTranslation();
  return <DataList label={t("ui.sectors.title")} height="fit" slide serverSorted rows={items} rowId={(item) => item.id}
    columns={columns} sort={state.sort} onSort={state.setSort} selected={state.chosen} onSelect={state.choose}
    onOpen={state.preview.show} empty={<EmptyState compact title={t("ui.sectors.waiting")} />} />;
}
