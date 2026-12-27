import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { useColumnChoices, useListDensity, type Density } from "@/lib/viewPrefs";
import { ColumnSettings } from "@/components/ui/column-settings";
import type { ListColumn } from "@/components/ui/data-list";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";

function DensityChoice({ dense }: { dense: boolean }) {
  const { t } = useTranslation();
  const [density, setDensity] = useListDensity();
  return (
    <div className={"mb-1.5 flex items-center gap-2 border-b px-1.5 pb-2 text-caption "
      + "text-muted-foreground"}>
      {t("ui.view.density")}
      <ToggleGroup type="single" spacing={0} variant="outline" className="ml-auto"
        aria-label={t("ui.view.density")} value={density ?? (dense ? "compact" : "comfortable")}
        onValueChange={(value) => value && setDensity(value as Density)}>
        {(["compact", "comfortable"] as const).map((value) => (
          <ToggleGroupItem key={value} value={value} className="h-control px-2 text-caption">
            {t(`ui.view.density_${value}`)}
          </ToggleGroupItem>
        ))}
      </ToggleGroup>
    </div>
  );
}

/**
 * The columns of a DataList that the reader wants, remembered in this browser under `name`, and
 * the button that chooses them (with the height of the rows) for the end of the FilterRow. A
 * column switched on by hand stays however narrow the list is. `dense` as given to the list.
 */
export function useListColumns<T>(name: string, all: readonly ListColumn<T>[], dense = false) {
  const { t } = useTranslation();
  const starts = useMemo(() => all.filter(({ hidden }) => hidden).map(({ id }) => id), [all]);
  const { choices, visible, set, reset, changed } = useColumnChoices(name, starts);
  const columns = useMemo(() => all
    .filter(({ id }, index) => !index || visible(id))
    .map((column) => choices[column.id] ? { ...column, priority: 0 } : column),
  [all, visible, choices]);
  const settings = (
    <ColumnSettings title={t("ui.view.columns_density")} changed={changed} onReset={reset}
      onChange={set}
      className="h-control rounded-control border-0 bg-muted px-control-x text-table text-foreground"
      columns={all.slice(1).map(({ id, label, head }) =>
        ({ id, label: label ?? head, shown: visible(id) }))}>
      <DensityChoice dense={dense} />
    </ColumnSettings>
  );
  return { columns, settings };
}
