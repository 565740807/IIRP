import { useSearchParams } from "react-router-dom";
import { RotationTab } from "@/components/sectors/RotationTab";
import { SectorCalendarEvents } from "@/components/sectors/SectorEvents";
import { SectorPerformance } from "@/components/sectors/SectorPerformance";
import { SECTOR_VIEWS } from "@/features";
import { useGuestSources } from "@/lib/access";

/** The views of the sectors page, by the ``tab`` of its address: its own and the features'. */
export function SectorsPage() {
  const [params] = useSearchParams();
  const tab = params.get("tab");
  const added = useGuestSources(SECTOR_VIEWS).find(({ id }) => id === tab);
  if (added) return <added.View />;
  if (tab === "calendar") return <SectorCalendarEvents />;
  return tab === "rotation" || tab === "interval" ? <RotationTab key={tab} /> : <SectorPerformance />;
}
