import { useTranslation } from "react-i18next";
import { useQuery } from "@tanstack/react-query";
import { tm } from "@/i18n";
import { client, unwrap } from "@/lib/api-client";
import { formatDay } from "@/lib/format";
import { INDICES, type IndexFilter as Index } from "@/lib/insiderOverview";
import { cn } from "@/lib/utils";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { ChoiceChip } from "@/components/ui/choice-chip";
import { etDay } from "@/lib/watchlist";

export function IndexFilter({ value, choose }: { value: Index; choose: (value: string) => void }) {
  const { t } = useTranslation();
  return <ToggleGroup type="single" size="sm" variant="outline" spacing={0} value={value} aria-label={t("ui.overview.index_label")} onValueChange={(next) => next && choose(next)}>
    {INDICES.map((index) => <ToggleGroupItem key={index} value={index} className="px-2.5">{t(`ui.overview.index.${index}`)}</ToggleGroupItem>)}
  </ToggleGroup>;
}

/** The same choice as a filter's button; its menu says how old the lists are. */
export function IndexChip({ value, choose }: { value: Index; choose: (value: string) => void }) {
  const { t } = useTranslation();
  return <ChoiceChip facet="index" label={t("ui.overview.index_label")} value={value} onValue={choose} changed={value !== "all"}
    options={INDICES.map((index) => ({ value: index, label: t(`ui.overview.index.${index}`) }))}
    note={<IndexStatus value="all" />} />;
}

const useIndices = () => useQuery({ queryKey: ["insider-indices"],
  queryFn: () => unwrap(client.GET("/api/v1/insider/indices")), staleTime: 60_000 });

/** A chosen list that could not be updated, which the reader should know without opening its menu. */
export function IndexTrouble({ value }: { value: Index }) {
  const { t } = useTranslation();
  return useIndices().data?.indices.filter((index) => index.error && index.index_name === value).map((index) => (
    <span key={index.index_name} className="text-warn">{t(`ui.overview.index.${index.index_name}`)} · {" "}
      {t("ui.overview.index_error", { reason: tm(index.error) })}</span>));
}

export function IndexStatus({ value }: { value: Index }) {
  const { t } = useTranslation();
  const query = useIndices();
  // A line high while it is read, so the list under it does not move when it comes.
  return <div className={cn("flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground", query.isPending && "min-h-4")}>
    {query.data?.indices.filter((index) => value === "all" || index.index_name === value).map((index) => <span key={index.index_name}>
      {t(`ui.overview.index.${index.index_name}`)} · {t("ui.overview.index_updated", { day: index.updated_at ? formatDay(etDay(index.updated_at)) : t("ui.overview.index_pending") })}
      {index.error && <span className="ml-1 text-warn">{t("ui.overview.index_error", { reason: tm(index.error) })}</span>}
    </span>)}
    {query.error && <span className="text-warn">{query.error.message}</span>}
  </div>;
}
