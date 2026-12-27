import { useTranslation } from "react-i18next";
import { benchmarkName } from "@/lib/analysis";
import { formatDay, formatEt, formatLocal } from "@/lib/format";
import type { Schemas } from "@/lib/api-client";
import { tm } from "@/i18n";
import { SourceLine } from "@/components/ui/source-line";

/** Every price input with its fetch and deletion time, and when the result itself is deleted. */
export function CacheTimes({ sources, expires }: { sources: Schemas["CacheSource"][]; expires?: string | null }) {
  const { t } = useTranslation();
  if (!sources.length) return null;
  return <span className="flex flex-col gap-1">
    {sources.map((source) => <span key={`${source.symbol}:${source.fetched_at}`} title={t("ui.time.local", { time: formatLocal(source.fetched_at) })}>
      {t("ui.analysis.cache_source", { symbol: benchmarkName(source.symbol), fetched: formatEt(source.fetched_at), expires: formatEt(source.expires_at) })}
      {source.local && (
        <span className="ml-1">· {t("ui.analysis.source.local_tag")}</span>
      )}
    </span>)}
    <span>{t("ui.analysis.cache_result", { expires: formatEt(expires) })}</span>
  </span>;
}

const ROW = "max-w-full";

/**
 * One line about the prices behind a result: "Prices: local long-term daily
 * prices · through the close of Oct 9" when every input was rebuilt from the
 * long-term daily prices, otherwise "24-hour cache · deleted <time>". A
 * pending daily update stays in the line; the ⓘ repeats it with the per-input
 * fetch and deletion times. The line shares its row with the export buttons.
 */
export function PriceSource({
  sources, expires, cutoff, refreshing, recomputing, note,
}: {
  sources: Schemas["CacheSource"][];
  expires?: string | null;
  cutoff?: string | null;
  refreshing: boolean;
  recomputing?: boolean;
  note?: string | null;
}) {
  const { t } = useTranslation();
  if (refreshing || recomputing) {
    return (
      <SourceLine busy className={ROW}>
        {recomputing ? t("ui.analysis.recomputing_prices") : t("ui.analysis.expired_refetching")}
      </SourceLine>
    );
  }
  // Without price inputs there is no cache to name; only a pending daily update gets a line.
  if (!sources.length) {
    if (!note) return null;
    const pending = tm(note);
    const details = <span className="font-medium">{pending}</span>;
    return <SourceLine className={ROW} details={details} attention>{pending}</SourceLine>;
  }
  const local = sources.every((source) => source.local);
  const through = cutoff ? formatDay(cutoff) : null;
  const summary = local
    ? t("ui.analysis.source.local", { day: through ?? "—" })
    : t("ui.analysis.source.cache", { expires: formatEt(expires), day: through ?? "—" });
  const details = (
    <>
      {note && <span className="font-medium">{tm(note)}</span>}
      <CacheTimes sources={sources} expires={expires} />
    </>
  );
  return (
    <SourceLine className={ROW} details={details} attention={!!note}>
      {note ? `${summary} · ${tm(note)}` : summary}
    </SourceLine>
  );
}
