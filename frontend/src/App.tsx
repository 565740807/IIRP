import { Suspense } from "react";
import {
  Link,
  Route,
  Routes,
} from "react-router-dom";
import { useTranslation } from "react-i18next";
import { LazyMotion, domAnimation, MotionConfig } from "motion/react";
import { FileSearch } from "lucide-react";
import { useReadingScroll } from "./lib/readingScroll";
import { AppShell } from "./components/shell/AppShell";
import { BlockSkeleton } from "./components/ui/states";
import { TapTitles } from "./components/ui/tap-title";
import { part } from "./lib/parts";
import { RefreshProvider } from "./lib/refresh";
import { FEATURES, PERSON_ACTIONS, SECTOR_VIEWS, TICKER_MARKS, WATCHLIST_SIGNALS } from "./features";
import { WatchlistSignalSources } from "./lib/watchlistSignals";
import { TickerMarkSources } from "./lib/tickerMarks";
import { PersonActionSources } from "./lib/personActions";
import { PageLanguage } from "./components/PageLanguage";
import { GuestPage } from "./components/shell/Guest";
import { useGuest, useGuestSources } from "./lib/access";
import { HomePage } from "./pages/Home";
const DataPage = part(() => import("./pages/Data").then((m) => m.DataPage),
  { at: ["/data"], namespaces: ["data", "settings"] });
const DiagnosticsPage = part(() => import("./pages/Diagnostics").then((m) => m.DiagnosticsPage),
  { at: ["/data/diagnostics"], namespaces: ["data", "settings"] });
const SupplementPage = part(() => import("./pages/Supplement").then((m) => m.SupplementPage),
  { at: ["/data/supplement"], namespaces: ["data", "settings"] });
const SeasonalPage = part(() => import("./pages/Seasonal").then((m) => m.SeasonalPage),
  { at: ["/analysis/monthly", "/analysis/interval"], namespaces: ["analysis"] });
const EventsPage = part(() => import("./pages/Events").then((m) => m.EventsPage),
  { at: ["/analysis/earnings", "/analysis/events"], namespaces: ["events", "analysis"] });
const CalendarEventsPage = part(() => import("./pages/CalendarEvents").then((m) => m.CalendarEventsPage),
  { at: ["/analysis/calendar"], namespaces: ["analysis"] });
const InsidersPage = part(() => import("./pages/Insiders").then((m) => m.InsidersPage),
  { at: ["/insiders"], namespaces: ["insider"] });
const CompanyPage = part(() => import("./pages/Company").then((m) => m.CompanyPage),
  { at: ["/companies/:id"], namespaces: ["insider"] });
const PersonPage = part(() => import("./pages/Person").then((m) => m.PersonPage),
  { at: ["/people/:id"], namespaces: ["insider"] });
const LatestFilingsPage = part(() => import("./pages/LatestFilings").then((m) => m.LatestFilingsPage),
  { at: ["/insiders/latest"], namespaces: ["insider"] });
const TransactionPage = part(() => import("./pages/Transaction").then((m) => m.TransactionPage),
  { at: ["/transactions/:id"], namespaces: ["insider"] });
// The features' views of the page are drawn like its own: their texts and code come with it.
const SECTOR_NAMESPACES = SECTOR_VIEWS.map(({ namespace }) => namespace);
const SectorsPage = part(() => import("./pages/Sectors").then((m) => m.SectorsPage),
  { at: ["/sectors"], namespaces: ["sectors", "analysis", "insider", ...SECTOR_NAMESPACES],
    beside: () => SECTOR_VIEWS.flatMap(({ View, Preview }) => Preview ? [View, Preview] : [View]) });
const MarketDetailPage = part(() => import("./pages/Market").then((m) => m.MarketDetailPage),
  { at: ["/market/:symbol"], namespaces: ["insider"] });


function Workbench() {
  const { t } = useTranslation();
  useReadingScroll();
  return (
    <AppShell>
      <Suspense
        fallback={
          // Page code still loading: placeholders in the page's usual shape, no spinner.
          <div className="space-y-4">
            <BlockSkeleton height="h-10" className="max-w-md" />
            <BlockSkeleton height="h-72" />
            <BlockSkeleton height="h-48" />
          </div>
        }
      >
        <Routes>
          <Route path="/" element={<GuestPage guest="read"><HomePage /></GuestPage>} />
          <Route path="/insiders/latest" element={<GuestPage guest="read"><PageLanguage namespaces={["insider", "translation"]}><LatestFilingsPage /></PageLanguage></GuestPage>} />
          <Route path="/insiders" element={<GuestPage guest="read"><PageLanguage namespaces={["insider", "translation"]}><InsidersPage /></PageLanguage></GuestPage>} />
          <Route path="/sectors" element={<GuestPage guest="read"><PageLanguage namespaces={["sectors", "analysis", "insider", ...SECTOR_NAMESPACES, "translation"]}><SectorsPage /></PageLanguage></GuestPage>} />
          <Route
            path="/analysis/monthly"
            element={<GuestPage guest="read"><PageLanguage namespaces={["analysis", "translation"]}><SeasonalPage key="monthly" kind="monthly" /></PageLanguage></GuestPage>}
          />
          <Route
            path="/analysis/interval"
            element={<GuestPage guest="read"><PageLanguage namespaces={["analysis", "translation"]}><SeasonalPage key="interval" kind="interval" /></PageLanguage></GuestPage>}
          />
          <Route
            path="/analysis/earnings"
            element={<GuestPage guest="read"><PageLanguage namespaces={["events", "analysis", "translation"]}><EventsPage key="earnings" kind="earnings" /></PageLanguage></GuestPage>}
          />
          <Route
            path="/analysis/events"
            element={<GuestPage guest="read"><PageLanguage namespaces={["events", "analysis", "translation"]}><EventsPage key="custom" kind="custom" /></PageLanguage></GuestPage>}
          />
          <Route
            path="/analysis/calendar"
            element={<GuestPage guest="read"><PageLanguage namespaces={["analysis", "translation"]}><CalendarEventsPage /></PageLanguage></GuestPage>}
          />
          <Route
            path="/data"
            element={<GuestPage><PageLanguage namespaces={["data", "settings", "translation"]}><DataPage /></PageLanguage></GuestPage>}
          />
          <Route path="/data/supplement" element={<GuestPage><PageLanguage namespaces={["data", "settings", "translation"]}><SupplementPage /></PageLanguage></GuestPage>} />
          <Route path="/data/diagnostics" element={<GuestPage><PageLanguage namespaces={["data", "settings", "translation"]}><DiagnosticsPage /></PageLanguage></GuestPage>} />
          <Route
            path="/companies/:id"
            element={<GuestPage guest="read"><PageLanguage namespaces={["insider", "translation"]}><CompanyPage /></PageLanguage></GuestPage>}
          />
          <Route
            path="/people/:id"
            element={<GuestPage guest="read"><PageLanguage namespaces={["insider", "translation"]}><PersonPage /></PageLanguage></GuestPage>}
          />
          <Route path="/transactions/:id" element={<GuestPage guest="read"><PageLanguage namespaces={["insider", "translation"]}><TransactionPage /></PageLanguage></GuestPage>} />
          <Route path="/market/:symbol" element={<GuestPage guest="read"><PageLanguage namespaces={["insider", "translation"]}><MarketDetailPage /></PageLanguage></GuestPage>} />
          {FEATURES.flatMap((feature) =>
            feature.routes.map((route) => <Route key={route.path} path={route.path} element={<GuestPage guest={route.guest}><PageLanguage namespaces={[feature.key, "translation"]}>{route.element}</PageLanguage></GuestPage>} />),
          )}
          <Route
            path="*"
            element={
              <section className="rounded-lg border border-dashed bg-card px-6 py-12 text-center">
                <FileSearch className="mx-auto size-10 text-muted-foreground" strokeWidth={1.2} aria-hidden />
                <h1 className="mt-3 text-base font-semibold">{t("ui.not_found.title")}</h1>
                <p className="mt-1 text-sm text-muted-foreground">{t("ui.not_found.description")}</p>
                <Link to="/" className="mt-3 inline-block text-sm font-medium underline-offset-2 hover:underline">
                  {t("ui.not_found.home")}
                </Link>
              </section>
            }
          />
        </Routes>
      </Suspense>
    </AppShell>
  );
}
const NO_SIGNALS: typeof WATCHLIST_SIGNALS = [];

export function App() {
  const guest = useGuest();
  // A guest has no watchlist (its marks are the owner's) and only the marks opened to guests.
  const marks = useGuestSources(TICKER_MARKS);
  const personActions = useGuestSources(PERSON_ACTIONS);
  return (
    <MotionConfig reducedMotion="user">
      <LazyMotion features={domAnimation}>
        <RefreshProvider>
          <TickerMarkSources.Provider value={marks}>
            <PersonActionSources.Provider value={personActions}>
              <WatchlistSignalSources.Provider value={guest ? NO_SIGNALS : WATCHLIST_SIGNALS}>
                <Workbench />
                <TapTitles />
              </WatchlistSignalSources.Provider>
            </PersonActionSources.Provider>
          </TickerMarkSources.Provider>
        </RefreshProvider>
      </LazyMotion>
    </MotionConfig>
  );
}
