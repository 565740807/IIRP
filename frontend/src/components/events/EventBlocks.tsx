import { useTranslation } from "react-i18next";
import { EarningsDaily } from "@/components/events/EarningsDaily";
import { groupings } from "@/components/events/eventColumns";
import { EventDetail } from "@/components/events/EventDetail";
import { EventsCard } from "@/components/events/EventsCard";
import type { EventStudy } from "@/components/events/eventStudy";
import { FirstSessionCard } from "@/components/events/FirstSessionCard";
import { GroupsCard } from "@/components/events/GroupsCard";
import { PathCard } from "@/components/events/PathCard";
import { TickersCard } from "@/components/events/TickersCard";
import { WindowsCard } from "@/components/events/WindowsCard";
import { Cell } from "@/components/layout/cells";
import { PreviewPane, usePreview } from "@/components/ui/preview-pane";

/**
 * The blocks under the answer: every event's path and first session beside how the windows and the
 * groups of events are distributed, then the sessions around an earnings date, every event with
 * the chosen one in full, and the tickers ranked.
 */
export function EventBlocks({ study }: { study: EventStudy }) {
  const { t } = useTranslation();
  const preview = usePreview();
  const { kind, results, result, selected } = study;
  // Beside the list stands the event chosen, or the latest one until one is.
  const shown = result.rows.find((row) => row.id === selected) ?? result.rows.at(-1);
  return (
    <>
      <Cell span={7} huge={4} chart><PathCard study={study} /></Cell>
      <Cell span={5} huge={3}><WindowsCard study={study} /></Cell>
      <Cell span={7} huge={3} chart><FirstSessionCard study={study} /></Cell>
      {groupings(result, results).length > 0 && <Cell span={5} huge={2}><GroupsCard study={study} /></Cell>}
      {kind === "earnings" && <Cell span={12}><EarningsDaily study={study} /></Cell>}
      <Cell span={8}><EventsCard study={study} preview={preview} shown={shown?.id ?? null} /></Cell>
      <Cell span={4} pane>
        <PreviewPane preview={preview} id={shown?.id ?? null} label={t("ui.events.detail.label")}>
          {(id) => {
            const row = result.rows.find((item) => item.id === id);
            return row && <EventDetail study={study} row={row} />;
          }}
        </PreviewPane>
      </Cell>
      {results.length > 1 && <Cell span={12}><TickersCard study={study} /></Cell>}
    </>
  );
}
