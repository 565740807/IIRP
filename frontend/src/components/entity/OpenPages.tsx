import type { MouseEvent, ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { LoaderCircle } from "lucide-react";
import { Button } from "@/components/ui/button";
import type { SeasonalKind } from "@/lib/analysis";
import { useEntityTabs } from "@/lib/entityExtensions";
import { sourceContext } from "@/lib/navigation";
import { useStartStudy } from "@/lib/startStudy";

const plainClick = (event: MouseEvent) =>
  event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey;

type Way = { key: string; label: ReactNode; to: string; run?: SeasonalKind; here?: boolean };

/**
 * The ways from a stock's or an instrument's page to what takes a whole page: the page's own and
 * the features' views (``own``, opened in place as ``?tab=``), and the studies of ``ticker``. A
 * click on monthly or interval starts the analysis at once with the conditions last used there,
 * as "Start" would (the server reuses an equal result it already holds); a second click before
 * the answer starts nothing more. Opened in a new browser tab, or when the start fails, the page
 * opens with the code filled in.
 */
export function OpenPages({ ticker, own = [], studies = ["monthly", "interval", "earnings"], address }: {
  ticker: string;
  own?: readonly { key: string; label: ReactNode }[];
  studies?: readonly ("monthly" | "interval" | "earnings")[];
  /** The page's own address with a tab. */
  address: (tab: string) => string;
}) {
  const { t } = useTranslation();
  const location = useLocation();
  const features = useEntityTabs().filter((tab) => tab.place !== "side");
  const study = useStartStudy();
  const ways: Way[] = [
    ...own.map((view) => ({ ...view, to: address(view.key), here: true })),
    ...features.map((tab) => ({ key: tab.key, label: tab.label, to: tab.to ?? address(tab.key), here: !tab.to })),
    ...studies.map((key) => ({ key, label: t(`ui.entity.stock.tab.${key}`),
      to: `/analysis/${key}?tickers=${encodeURIComponent(ticker)}`,
      run: key === "earnings" ? undefined : key })),
  ];
  const open = (event: MouseEvent, way: Way) => {
    if (!way.run || !plainClick(event)) return;
    event.preventDefault();
    study.start(way.run, ticker);
  };
  return (
    <nav aria-labelledby="open-pages-title">
      <h2 id="open-pages-title" className="mb-2 text-block font-semibold">{t("ui.entity.pages")}</h2>
      <div className="flex flex-wrap gap-2">
        {ways.map((way) => (
          <Button key={way.key} asChild size="control" variant="secondary">
            {/* A view in place keeps this page's state, and so the way back. */}
            <Link to={way.to} state={way.here ? location.state : sourceContext(location)}
              data-stock-tab={way.key} onClick={(event) => open(event, way)}>
              {way.label}
              {way.run && study.pending === way.run && <LoaderCircle className="motion-safe:animate-spin" />}
            </Link>
          </Button>
        ))}
      </div>
    </nav>
  );
}
