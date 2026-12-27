import { ChangesCard } from "@/components/home/ChangesCard";
import { HomeHead, LateQuotes } from "@/components/home/HomeHead";
import { IndexStrip } from "@/components/home/IndexStrip";
import { InsiderFeed } from "@/components/home/InsiderFeed";
import { SectorCard } from "@/components/home/SectorCard";
import { OverviewLayout } from "@/components/layout/overview-layout";
import { SecContactBanner } from "@/components/shell/SecContact";
import { HomeSections } from "@/lib/pageExtensions";

/**
 * What the market did and what is new: the chosen indexes, the watched stocks with something to
 * notice, the live Insider filings, the sectors and the installed modules' blocks.
 */
export function HomePage() {
  return (
    <OverviewLayout head={<HomeHead />} notice={<><SecContactBanner /><LateQuotes /></>}
      strip={<IndexStrip />} lead={<HomeSections place="lead" />} main={<><ChangesCard /><InsiderFeed /></>}
      side={<><SectorCard /><HomeSections place="side" /></>} />
  );
}
