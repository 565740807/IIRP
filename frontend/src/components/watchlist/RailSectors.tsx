import { useTranslation } from "react-i18next";
import type { RailSector } from "@/lib/watchlist";
import { Segmented } from "@/components/ui/segmented";

const ALL = "all";

/**
 * The sector filter above the rows: "All", then each sector among the watched stocks with how
 * many it has (as ``sectorCounts`` orders them). Wider than its place it scrolls sideways, the
 * chosen sector in view.
 */
export function RailSectors({ sectors, chosen, choose }: {
  sectors: readonly RailSector[];
  chosen: string | null;
  choose: (sector: string | null) => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="px-2.5 pb-1.5" data-rail-sectors>
      <Segmented label={t("ui.watchlist.rail.sector.label")} value={chosen ?? ALL}
        onValue={(value) => choose(value === ALL ? null : value)}
        options={[{ value: ALL, label: t("ui.watchlist.rail.sector.all") }, ...sectors.map((sector) => ({
          value: sector.id, label: `${t(sector.name_key)} ${sector.count}` }))]} />
    </div>
  );
}
