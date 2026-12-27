import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { formatNumber } from "@/lib/format";
import type { IndexFilter as Index } from "@/lib/insiderOverview";
import { Field } from "@/components/ui/field";
import type { FilterChip } from "@/components/ui/filter-bar";
import { FilterRow } from "@/components/ui/filter-row";
import { ChoiceChip } from "@/components/ui/choice-chip";
import { NumberInput } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { SizeFilterFields, useSizeChips, type SizePresets } from "@/components/size/SizeFilters";
import { WatchFilter } from "@/components/watchlist/WatchFilter";
import { IndexChip } from "../IndexFilter";
import {
  changedSecondary, COMPANY_SORTS, DEFAULTS, periodName, PERIODS, ROLES, sectorOptions, type Filters, type Tab,
} from "./filters";

/** The filters behind "More" that differ from their defaults, each with its own remove. */
function useApplied({ values, size, setters }: Filters): FilterChip[] {
  const { t } = useTranslation();
  const named = (name: string, value: string) => t("ui.filter.chip", { name, value });
  const cluster = t("ui.overview.cluster_label");
  const chips: [keyof typeof DEFAULTS, string, (value: string) => void][] = [
    ["minimum", named(t("ui.overview.minimum"), formatNumber(values.minimum)), setters.setMinimum],
    ["exclude", t("ui.overview.exclude_plans"), setters.setExclude],
    ["clusterPeople", named(cluster, t("ui.overview.at_least_people", { count: Number(values.clusterPeople) })), setters.setClusterPeople],
    ["clusterDays", named(cluster, periodName(t, values.clusterDays)), setters.setClusterDays],
    ["excludeCluster", named(cluster, t("ui.overview.plans_included")), setters.setExcludeCluster],
  ];
  const sizeChips = useSizeChips(size, setters.setSize);
  return [...chips.filter(([name]) => values[name] !== DEFAULTS[name])
    .map(([name, label, set]) => ({ id: name, label, onRemove: () => set(DEFAULTS[name]) })), ...sizeChips];
}

/** Period, index, watchlist, sector and role in one row; the amount, 10b5-1, the rule of the
 * clusters and the company's size under "More"; on the companies' tab their order. */
export function OverviewFilters({ filters, tab, sectors, presets, end }: {
  filters: Filters; tab: Tab; sectors: readonly string[]; presets: SizePresets | null; end?: ReactNode;
}) {
  const { t } = useTranslation();
  const { values, size, setters } = filters;
  const applied = useApplied(filters);
  const shown = [["index", setters.setIndex], ["watchlist", setters.setWatchlist], ["sector", setters.setSector],
    ["days", setters.setDays], ["role", setters.setRole]] as const;
  const changed = shown.filter(([name]) => values[name] !== DEFAULTS[name]);
  const reset = () => {
    changed.forEach(([name, set]) => set(DEFAULTS[name]));
    applied.forEach((chip) => chip.onRemove());
  };
  const plans = (name: "exclude" | "excludeCluster", label: string, set: (value: string) => void) => (
    <Field name={label}><Switch checked={values[name] === "true"} onChecked={(on) => set(String(on))} /></Field>
  );
  return <FilterRow label={t("ui.filter.label")} applied={applied} onReset={changed.length || applied.length ? reset : undefined}
    moreChanged={changedSecondary(filters)}
    facets={<>
      <ChoiceChip facet="days" label={t("ui.overview.time_label")} value={values.days} changed={values.days !== DEFAULTS.days}
        onValue={setters.setDays} note={t("ui.overview.period_rule")}
        options={PERIODS.map((value) => ({ value, label: periodName(t, value) }))} />
      <IndexChip value={values.index as Index} choose={setters.setIndex} />
      <WatchFilter chosen={values.watchlist === "true"} choose={(on) => setters.setWatchlist(String(on))} />
      <ChoiceChip facet="sector" label={t("ui.overview.sector_label")} value={values.sector} changed={values.sector !== DEFAULTS.sector}
        onValue={setters.setSector} options={sectorOptions(t, values.sector, sectors)} note={t("ui.overview.sector_rule")} />
      <ChoiceChip facet="role" label={t("ui.overview.role_label")} value={values.role} changed={values.role !== DEFAULTS.role}
        onValue={setters.setRole} options={ROLES.map((value) => ({ value, label: t(`ui.overview.role.${value}`) }))} />
      {tab === "companies" && <ChoiceChip facet="sort" label={t("ui.overview.company_sort_label")} value={values.companySort}
        onValue={setters.setCompanySort} options={COMPANY_SORTS.map((value) => ({ value, label: t(`ui.overview.company_sort.${value}`) }))} />}
    </>}
    more={<>
      <Field name={t("ui.overview.minimum")}>
        <NumberInput type="number" min="0" step="1000" className="w-28" value={values.minimum}
          accepts={(value) => !value || Number(value) >= 0} onValue={(value) => setters.setMinimum(value || "0")} />
      </Field>
      {plans("exclude", t("ui.overview.exclude_plans"), setters.setExclude)}
      <div className="space-y-2 border-t pt-2.5">
        <p className="font-semibold">{t("ui.overview.cluster_label")}</p>
        <Field name={t("ui.overview.cluster_people")}>
          <Select value={values.clusterPeople} onValue={setters.setClusterPeople}
            options={["2", "3"].map((value) => ({ value, label: t("ui.overview.at_least_people", { count: Number(value) }) }))} />
        </Field>
        <Field name={t("ui.overview.cluster_window")}>
          <Select value={values.clusterDays} onValue={setters.setClusterDays}
            options={["7", "14", "30"].map((value) => ({ value, label: periodName(t, value) }))} />
        </Field>
        {plans("excludeCluster", t("ui.overview.exclude_cluster_plans"), setters.setExcludeCluster)}
      </div>
      <SizeFilterFields values={size} set={setters.setSize} presets={presets} />
    </>}
    end={end} />;
}
