import { Trans, useTranslation } from "react-i18next";
import { pct } from "@/lib/analysis";
import { ResultSlot } from "@/lib/resultExtensions";
import { eventFigures, FEW_EVENTS } from "@/lib/events";
import type { EventStudy } from "@/components/events/eventStudy";
import { SectorNote } from "@/components/analysis/References";
import { Conclusion } from "@/components/ui/conclusion";
import { SignedValue } from "@/components/ui/signed-value";

/**
 * The answer first: how the first session able to react went, in one sentence, with what weakens
 * it (few events, a share of rises like a coin's) and where this ticker stands among several.
 */
export function EventAnswer({ study }: { study: EventStudy }) {
  const { t } = useTranslation();
  const { kind, analysis, result, benchmark, basis } = study;
  const reaction = result.summary.reaction;
  const across = analysis.comparison;
  const notes = [
    reaction?.n && reaction.n < FEW_EVENTS ? t("ui.events.answer.few", { count: reaction.n })
      : reaction?.coin_flip ? t("ui.events.answer.coin") : null,
    across.count > 1 ? t("ui.events.conclusion.across", { count: across.count, high: pct(across.high, 2),
      high_ticker: across.high_ticker, low: pct(across.low, 2), low_ticker: across.low_ticker }) : null,
  ].filter(Boolean);
  return (
    <div id="e-summary" className="scroll-mt-[calc(var(--bar-height)+1rem)]">
      <Conclusion id={result.symbol} figures={eventFigures(result, benchmark)}
        extra={<ResultSlot name="header" basis={basis} symbol={result.symbol} onLocate={study.onLocate} />}
        note={<>
          {notes.map((note) => <span key={note}>{note}</span>)}
          <SectorNote reference={result.sector} included={result.sector_comparison_included} />
        </>}>
        {reaction?.n ? (
          <Trans t={t} i18nKey={`ui.events.answer.${kind}`} count={reaction.n}
            values={{ ticker: result.symbol, title: analysis.title, up: reaction.up, median: pct(reaction.median, 2),
              abs: pct(reaction.abs_median, 2).replace(/^\+/, "") }}
            components={{ tone: <SignedValue as="ratio" digits={2} value={reaction.median} /> }} />
        ) : t(result.rows.length ? "ui.events.conclusion.empty" : "ui.events.conclusion.filtered", { ticker: result.symbol })}
      </Conclusion>
    </div>
  );
}
