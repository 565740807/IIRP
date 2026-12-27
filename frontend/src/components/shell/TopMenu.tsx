import { lazy, Suspense, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ClipboardList, Database, LoaderCircle, RefreshCw, Settings, SlidersHorizontal, TriangleAlert } from "lucide-react";
import { tm } from "@/i18n";
import { MaySave, OwnerOnly, useGuest } from "@/lib/access";
import { formatEt } from "@/lib/format";
import { healthAnchor, useHealthIssues } from "@/lib/healthIssues";
import { useMyBatches } from "@/lib/personalTasks";
import { useRefresh } from "@/lib/refresh";
import { openSettings } from "@/lib/settings";
import { cn } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { IconButton } from "@/components/ui/icon-button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { DRAWER_PROMPT, RecoveryBoundary } from "@/components/ui/recovery";
import { BlockSkeleton } from "@/components/ui/states";
import { useThemeChoice } from "@/lib/display";
import { ThemeSwitch } from "@/components/settings/Appearance";
import { LanguageSwitch } from "./LanguageSwitch";

const TaskPanel = lazy(() => import("./Tasks").then((module) => ({ default: module.TaskPanel })));

const ITEM = "h-auto min-h-control w-full justify-start gap-2 px-2 text-left text-body font-normal whitespace-normal";

/** How the two sources stand, and a check for new data now. A guest's only reads the status again. */
function DataStatus() {
  const { t } = useTranslation();
  const guest = useGuest();
  const { refreshing, freshness, error, checkNow } = useRefresh();
  const sources = (freshness?.sources ?? {}) as Record<string, { stage?: string; last_checked_at?: string | null } | undefined>;
  return (
    <div className="px-2 py-1.5" data-menu-status>
      {(["sec", "market"] as const).map((key) => sources[key] && (
        <p key={key} className="text-caption text-muted-foreground">
          {t(`ui.refresh.source.${key}`)}: {tm(sources[key]?.stage)}
          {sources[key]?.last_checked_at && <> · {formatEt(sources[key]?.last_checked_at, { date: false })}</>}
        </p>
      ))}
      {error && <p role="alert" className="text-caption text-warn">{error.message}</p>}
      <Button variant="secondary" size="control" className="mt-1.5" onClick={checkNow} aria-busy={refreshing}>
        <RefreshCw className={cn(refreshing && "motion-safe:animate-spin")} />
        {t(refreshing ? "ui.refresh.refreshing" : guest ? "ui.refresh.status" : "ui.refresh.check_now")}
      </Button>
    </div>
  );
}

/** The theme, at hand without opening the settings. */
function ThemeRow() {
  const choice = useThemeChoice();
  return (
    <div className="mt-1 border-t px-2 pt-2 pb-1" data-menu-theme>
      <ThemeSwitch choice={choice} fill />
      {choice.save.error && <p role="alert" className="mt-1 text-caption text-warn">{choice.save.error.message}</p>}
    </div>
  );
}

/** The owner's tasks: how many run or wait, and how many need attention. A guest reads none. */
function useTaskCounts() {
  const counts = useMyBatches("active", !useGuest()).data?.counts ?? {};
  return { running: (counts.running ?? 0) + (counts.waiting ?? 0), attention: counts.attention ?? 0 };
}

/** Beside the menu while there is something to say: the number of tasks running, else needing
 * attention. Always in the page for the drawer's focus to return to while it is open. */
function TaskMark({ running, attention, shown, open }: {
  running: number; attention: number; shown: boolean; open: () => void;
}) {
  const { t } = useTranslation();
  if (!shown) return null;
  // The label says both numbers itself.
  return (
    <IconButton label={t("ui.tasks.entry_label", { running, attention })} data-count={running || attention || undefined}
      data-tasks-mark onClick={open}>
      {running ? <LoaderCircle className="motion-safe:animate-spin" /> : <ClipboardList />}
    </IconButton>
  );
}

/**
 * The top bar's last buttons: the owner's tasks while any run or need attention, and one menu for
 * all that is about the installation rather than the market: what needs attention (marked on the
 * button), how fresh the data are, tasks, settings and the data page. A guest finds the status and,
 * with an identity, their settings. The language is here where the bar has no room for it.
 */
export function TopMenu() {
  const { t } = useTranslation();
  const guest = useGuest();
  const { error } = useRefresh();
  const issues = useHealthIssues();
  const [open, setOpen] = useState(false);
  const [tasks, setTasks] = useState<"active" | "attention" | null>(null);
  const counts = useTaskCounts();
  // What opens from the menu gives the focus back to its button; the menu's own row will be gone.
  const leave = () => {
    if (open) document.querySelector<HTMLElement>("[data-top-menu]")?.focus();
    setOpen(false);
  };
  const showTasks = () => {
    leave();
    setTasks(counts.running || !counts.attention ? "active" : "attention");
  };
  const then = (action: () => void) => () => { leave(); action(); };
  const item = (icon: ReactNode, text: ReactNode, act: () => void, more?: ReactNode) => (
    <Button variant="ghost" className={ITEM} onClick={act}>{icon}<span className="min-w-0 flex-1">{text}</span>{more}</Button>
  );
  const name = t(guest ? "ui.nav.menu_guest" : "ui.nav.menu");
  return <>
    {!guest && <TaskMark {...counts} shown={tasks !== null || counts.running + counts.attention > 0} open={showTasks} />}
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <IconButton label={issues.length ? `${name} ${t("ui.nav.health_issue")}` : name} mark={issues.length > 0}
          data-top-menu className={cn(issues.length > 0 && "data-mark:after:bg-destructive", error && "text-warn")}>
          <SlidersHorizontal />
        </IconButton>
      </PopoverTrigger>
      <PopoverContent className="max-h-[calc(100dvh-var(--topbar-h)-1rem)] w-72 overflow-y-auto p-1.5" data-top-menu-content>
        {issues.map(({ key, message }) => (
          <Button key={key} asChild variant="ghost" className={cn(ITEM, "text-destructive")}>
            <Link to={`/data#${encodeURIComponent(healthAnchor(key))}`} onClick={() => setOpen(false)} data-menu-issue>
              <TriangleAlert /><span className="min-w-0 flex-1">{tm(message)}</span></Link>
          </Button>
        ))}
        <DataStatus />
        <div className="mt-1 border-t pt-1">
          <OwnerOnly>
            {item(<ClipboardList />, t("ui.tasks.title"), showTasks, counts.running + counts.attention > 0
              && <Badge variant={counts.running ? "default" : "outline"} className="tabular-nums">{counts.running || counts.attention}</Badge>)}
          </OwnerOnly>
          <MaySave>{item(<Settings />, t("ui.settings.open"), then(() => openSettings("display")))}</MaySave>
          <OwnerOnly>
            <Button asChild variant="ghost" className={ITEM}>
              <Link to="/data" onClick={() => setOpen(false)} data-menu-data><Database />{t("ui.nav.data")}</Link>
            </Button>
          </OwnerOnly>
        </div>
        <MaySave><ThemeRow /></MaySave>
        <div className="mt-1 hidden border-t px-2 pt-2 pb-1 compact:block" data-menu-language>
          <LanguageSwitch />
        </div>
      </PopoverContent>
    </Popover>
    {tasks && <RecoveryBoundary onDismiss={() => setTasks(null)} className={DRAWER_PROMPT}>
      <Suspense fallback={<BlockSkeleton height="h-screen" className="fixed top-0 right-0 z-50 w-[420px]" />}>
        <TaskPanel open onOpenChange={(next) => { if (!next) setTasks(null); }} initialCategory={tasks} />
      </Suspense>
    </RecoveryBoundary>}
  </>;
}
