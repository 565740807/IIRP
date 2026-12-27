import { useTranslation } from "react-i18next";
import { formatMoney } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import type { FilterChip } from "@/components/ui/filter-bar";
import { NumberInput } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";

/**
 * Market cap, price and 20-session average dollar volume filters, shared by the lists that
 * show company size. Each is off ("0", every row shown) until switched on, when it starts from
 * the server's configured value. The server filters and counts; this only shows the choices.
 */
export const SIZE_FILTERS = ["market_cap", "price", "dollar_volume"] as const;
export type SizeFilter = (typeof SIZE_FILTERS)[number];
export type SizeValues = Record<SizeFilter, string>;
export type SizePresets = {
  market_cap: number; market_cap_steps: number[]; price: number;
  dollar_volume: number; dollar_volume_steps: number[];
};
/** A filter value: "0" (off) or a positive amount in dollars. */
export const SIZE_VALUE = /^\d{1,15}(\.\d{1,2})?$/;
export const SIZE_OFF = "0";

export function sizeOn(value: string) {
  return value !== SIZE_OFF && Number(value) > 0;
}

function money(value: string | number) {
  return formatMoney(value, { trimZeros: true });
}

/** The three switches and values, for a "More filters" panel. */
export function SizeFilterFields({ values, set, presets }: {
  values: SizeValues; set: (name: SizeFilter, value: string) => void; presets: SizePresets | null;
}) {
  const { t } = useTranslation();
  const steps = (name: SizeFilter) => {
    const served = (name === "market_cap" ? presets?.market_cap_steps : presets?.dollar_volume_steps) ?? [];
    // A linked value that is not a step stays choosable.
    return [...new Set([...served, Number(values[name])])].sort((a, b) => a - b)
      .map((step) => ({ value: String(step), label: money(step) }));
  };
  return <div className="space-y-2 border-t pt-2.5" data-size-filters>
    <p className="font-semibold">{t("ui.size.title")}</p>
    {SIZE_FILTERS.map((name) => {
      const on = sizeOn(values[name]);
      const label = t(`ui.size.${name}`);
      return <Field key={name} name={label} group data-size-filter={name}>
        {on && (name === "price"
          ? <NumberInput min="0.01" step="0.5" aria-label={label} className="w-20" value={values.price}
            accepts={(value) => SIZE_VALUE.test(value) && Number(value) > 0} onValue={(value) => set("price", value)}/>
          : <Select aria-label={label} value={String(Number(values[name]))} options={steps(name)}
            onValue={(value) => set(name, value)}/>)}
        <Switch aria-label={label} checked={on} disabled={!presets && !on}
          onChecked={(next) => set(name, next ? String(presets?.[name] ?? SIZE_OFF) : SIZE_OFF)}/>
      </Field>;
    })}
    <p className="text-caption text-muted-foreground">{t("ui.size.note")}</p>
  </div>;
}

/** A removable chip for each size filter that is on. */
export function useSizeChips(values: SizeValues, set: (name: SizeFilter, value: string) => void): FilterChip[] {
  const { t } = useTranslation();
  return SIZE_FILTERS.filter((name) => sizeOn(values[name])).map((name) => ({
    id: `size_${name}`,
    label: t(`ui.size.chip.${name}`, { value: money(values[name]) }),
    onRemove: () => set(name, SIZE_OFF),
  }));
}

/** Above a list while a size filter is on: how many rows it hid, how many of them for want of data. */
export function SizeHiddenNote({ hidden, missing, clear }: {
  hidden: number; missing: number; clear: () => void;
}) {
  const { t } = useTranslation();
  return <div className="flex flex-wrap items-center gap-2 text-caption text-muted-foreground"
    data-size-hidden>
    <span className="tabular-nums">{t("ui.size.hidden", { count: hidden, missing })}</span>
    <Button variant="link" size="control" className="px-0 text-caption" onClick={clear}>{t("ui.size.clear")}</Button>
  </div>;
}

/** A compact market value; one estimated from a trade price is marked "≈". */
export function MarketCap({ value, basis }: { value?: string | null; basis?: string | null }) {
  const { t } = useTranslation();
  if (value == null) return <span className="text-muted-foreground">—</span>;
  const estimated = basis === "trade_price";
  return <span className="tabular-nums" title={estimated ? t("ui.size.estimated") : undefined}>
    {estimated && "≈"}{money(value)}
  </span>;
}
