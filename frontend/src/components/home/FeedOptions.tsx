import { useTranslation } from "react-i18next";
import { SlidersHorizontal } from "lucide-react";
import type { Schemas } from "@/lib/api-client";
import { FILTERS, ORDERS, type Filter, type useFeedChoices } from "@/lib/insiderFeed";
import { INDICES } from "@/lib/insiderOverview";
import type { FeedColumns } from "@/lib/feedColumns";
import type { useColumnChoices } from "@/lib/viewPrefs";
import { IndexStatus } from "@/components/insider/IndexFilter";
import { NControl } from "@/components/insider/NControl";
import { Chip } from "@/components/ui/chip";
import { Field } from "@/components/ui/field";
import type { FilterChip } from "@/components/ui/filter-bar";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Segmented } from "@/components/ui/segmented";
import { Select } from "@/components/ui/select";
import { Checkbox, Switch } from "@/components/ui/switch";
import { useWatchFilter } from "@/components/watchlist/WatchFilter";

type Choices = ReturnType<typeof useFeedChoices>;

/** The filters that differ from their defaults, each with its way back. */
export function useAppliedFilters({ filter, order, index, setIndex, watchChoice, setWatch, choose }: Choices) {
  const { t } = useTranslation();
  const named = (name: string, value: string) => t("ui.filter.chip", { name: t(name), value: t(value) });
  return [
    index !== "all" && { id: "index", label: t(`ui.overview.index.${index}`), onRemove: () => setIndex("all") },
    watchChoice === "true" && { id: "watchlist", label: t("ui.watchlist.filter.label"), onRemove: () => setWatch("false") },
    filter !== "focus" && { id: "filter", label: named("ui.feed.filter_label", `ui.feed.filter.${filter}`),
      onRemove: () => choose("filter", "focus", "focus") },
    order !== "accepted" && { id: "order", label: named("ui.feed.order_label", `ui.feed.order.${order}`),
      onRemove: () => choose("order", "accepted", "accepted") },
  ].filter((chip): chip is FilterChip => !!chip);
}

/** Which filings the feed lists, in what order, and what it says of each, behind one button. */
export function FeedOptions({ choices, changed, columns, columnChoices, n, today }: {
  choices: Choices;
  /** How many filters differ from their defaults. */
  changed: number;
  columns: FeedColumns;
  columnChoices: ReturnType<typeof useColumnChoices>;
  n: number;
  today?: Schemas["ProvisionalToday"] | null;
}) {
  const { t } = useTranslation();
  const { filter, order, index, setIndex, watchChoice, setWatch, choose } = choices;
  const watch = useWatchFilter(watchChoice === "true");
  const shown = [
    { id: "shares", label: t("ui.feed.column.shares") },
    { id: "compare", label: t("ui.feed.column.compare") },
    { id: "before", label: t("ui.window.before_head_long", { n }) },
    { id: "after", label: t("ui.window.after_head_long", { n }) },
    { id: "filed", label: t("ui.feed.column.filed") },
  ] as const;
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Chip label={t("ui.home.feed.options")} count={changed || undefined} changed={changed > 0} data-feed-options>
          <SlidersHorizontal className="size-3.5" aria-hidden />
        </Chip>
      </PopoverTrigger>
      <PopoverContent align="end" data-feed-options-panel
        className="max-h-(--radix-popover-content-available-height) w-80 max-w-[calc(100vw-1rem)] space-y-3.5 overflow-y-auto rounded-block">
        <div className="space-y-1.5">
          <Field name={t("ui.overview.index_label")} stack>
            <Segmented fill value={index} onValue={setIndex}
              options={INDICES.map((value) => ({ value, label: t(`ui.overview.index.${value}`) }))} />
          </Field>
          <IndexStatus value={index} />
        </div>
        {watch.offered && (
          <Field name={t("ui.watchlist.filter.label")} note={watch.empty ? t("ui.watchlist.filter.empty")
            : t(watch.active ? "ui.watchlist.filter.on" : "ui.watchlist.filter.off", { count: watch.count })}>
            <Switch checked={watch.active} disabled={watch.empty} onChecked={(on) => setWatch(String(on))} data-watch-filter />
          </Field>
        )}
        <Field name={t("ui.feed.filter_label")} note={t("ui.feed.filter_tip.focus")} stack>
          <Select value={filter} onValue={(value: Filter) => choose("filter", value, "focus")} className="w-full" data-feed-type
            options={FILTERS.map((value) => ({ value, label: t(`ui.feed.filter.${value}`) }))} />
        </Field>
        <Field name={t("ui.feed.order_label")} stack>
          <Segmented fill value={order} onValue={(value) => choose("order", value, "accepted")}
            options={ORDERS.map((value) => ({ value, label: t(`ui.feed.order.${value}`) }))} />
        </Field>
        <Field name={t("ui.window.n_label")} group><NControl today={today} /></Field>
        <Field name={t("ui.view.columns")} group stack
          onReset={columnChoices.changed ? columnChoices.reset : undefined}>
          <div className="grid w-full" data-feed-columns>
            {shown.map(({ id, label }) => (
              <Checkbox key={id} checked={columns[id]} onChecked={(on) => columnChoices.set(id, on)}>{label}</Checkbox>
            ))}
          </div>
        </Field>
      </PopoverContent>
    </Popover>
  );
}
