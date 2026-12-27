import { useEffect, type ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useRefresh } from "@/lib/refresh";
import { pageKey } from "@/lib/pages";
import { cn } from "@/lib/utils";
import { TooltipProvider } from "@/components/ui/tooltip";
import { ColorNotice } from "./ColorNotice";
import { Search } from "./Search";
import { SettingsWindow } from "./Settings";
import { NewVersionNotice, RecoveryBoundary } from "@/components/ui/recovery";
import { PageExtensions, PageSlot, usePageTools } from "@/lib/pageExtensions";
import { useSections } from "@/lib/currentSection";
import { SectionHead } from "./SectionHead";
import { LanguageSwitch } from "./LanguageSwitch";
import { TopMenu } from "./TopMenu";
import { TopNav } from "./TopNav";
import { RailToggle, WatchlistRail } from "@/components/watchlist/WatchlistRail";
import { SHELL_EXTENSIONS, SETTINGS_EXTENSIONS, DATA_EXTENSIONS } from "@/features";
import { MaySave, useGuest, useGuestSources, useSandboxAccess } from "@/lib/access";
import { GuestBadge, SandboxEnding } from "./Guest";

const OWNER_EXTENSIONS = [...SHELL_EXTENSIONS, ...SETTINGS_EXTENSIONS, ...DATA_EXTENSIONS];

/** A guest's shell mounts only the module parts opened to guests, never settings or data sections. */
export function AppShell({ children }: { children: ReactNode }) {
  const guestSources = useGuestSources(SHELL_EXTENSIONS);
  return <PageExtensions sources={useGuest() ? guestSources : OWNER_EXTENSIONS}><ShellContent>{children}</ShellContent></PageExtensions>;
}
function ShellContent({ children }: { children: ReactNode }) {
  const { t, i18n } = useTranslation();
  const guest = useGuest();
  const access = useSandboxAccess();
  const location = useLocation();
  const { refreshing } = useRefresh();
  const tools = usePageTools();
  const key = tools.map(tool => tool.title?.(location.pathname)).find(Boolean) ?? pageKey(location.pathname);
  // A section's page shows the section's name and its own tab; any other page has its name for
  // assistive technology only.
  const { current } = useSections();
  const shown = current?.head ? current : null;
  const page = t(`ui.page.${key}`);
  const title = shown ? [...new Set([t(shown.tab.label), t(shown.section.label)])].join(" · ") : page;
  useEffect(() => {
    document.title = `${title} · IIRP`;
  }, [title, i18n.language]);
  return (
    <TooltipProvider delayDuration={300}>
      <a href="#main-content" className={cn("sr-only focus:not-sr-only focus:fixed focus:top-2",
        "focus:left-2 focus:z-50 focus:rounded focus:bg-card focus:px-3 focus:py-2")}>
        {t("ui.nav.skip")}
      </a>
      <NewVersionNotice />
      <SandboxEnding expires={access.expires} />
      {/* A guest without an identity sees the default colors and cannot save a choice. */}
      <MaySave><ColorNotice /></MaySave>
      <header data-scroll-header
        className={cn("sticky top-0 z-30 flex h-topbar items-center gap-(--topbar-gap) border-b",
          "bg-background/90 px-(--topbar-px) backdrop-blur")}>
        <MaySave><RailToggle bar /></MaySave>
        <Link to="/" className="flex shrink-0 items-center gap-2 pr-3 compact:hidden"
          aria-label={t("ui.nav.brand_home")}>
          <span className="text-base font-semibold tracking-tight">IIRP</span>
        </Link>
        {/* A page without a section's head has its name here, for assistive technology, unless its
            own head has the title. */}
        {!shown && <h1 data-page-title className={cn("sr-only",
          "[[data-titled]_&]:hidden")}>{page}</h1>}
        <TopNav />
        <div className="ml-auto flex shrink-0 items-center gap-(--topbar-gap) touch-input:ml-0">
          <Search />
          {guest && <GuestBadge {...access} />}
          <PageSlot name="header" />
          <TopMenu />
          <LanguageSwitch className="compact:hidden" />
        </div>
        <MaySave><SettingsWindow /></MaySave>
        {refreshing && (
          <div className="absolute inset-x-0 bottom-0 h-0.5 overflow-hidden" role="progressbar"
            aria-label={t("ui.refresh.refreshing")}>
            <div className="h-full w-full origin-left bg-primary/60 motion-safe:animate-progress" />
          </div>
        )}
      </header>
      {/*
        Below the top bar: the watched stocks (beside the page or a drawer over it; the reader's
        own, so not for a guest without an identity), then the
        page, which keeps its min-w-0 so it narrows instead of overflowing. A page marked
        ``data-wide-page`` takes the whole width instead of stopping at 1600px, and one built
        with a skeleton (components/layout) has its own margins too.
      */}
      <div data-shell-body className="flex min-h-[calc(100vh-var(--topbar-h))]">
        <MaySave><WatchlistRail /></MaySave>
        <main id="main-content" tabIndex={-1}
          className={cn("mx-auto w-full max-w-[1600px] min-w-0 flex-1 px-6 py-5 outline-none",
            "has-[[data-wide-page]]:max-w-none has-[[data-layout]]:max-w-none has-[[data-layout]]:p-0")}>
          {shown && shown.tab.head !== "own" && <SectionHead className="mb-3" />}
          {/* A page that fails to render keeps the navigation, search and header usable. */}
          <RecoveryBoundary resetKey={location.pathname}>{children}</RecoveryBoundary>
        </main>
      </div>
    </TooltipProvider>
  );
}
