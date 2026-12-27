import { createContext, useContext, useEffect, useRef, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { SlidersHorizontal } from "lucide-react";
import i18n from "@/i18n";
import { benchmarkName } from "@/lib/analysis";
import { SummaryTickers, type SummaryTickerSpec } from "@/components/analysis/SummaryTickers";
import { Cell } from "@/components/layout/cells";
import { StudyLayout } from "@/components/layout/study-layout";
import { Skeleton } from "@/components/ui/skeleton";
import { SectionHead } from "@/components/shell/SectionHead";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Chip } from "@/components/ui/chip";
import { FilterRow } from "@/components/ui/filter-row";
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetTrigger } from "@/components/ui/sheet";

/**
 * One value of the condition summary; `field` names the drawer field that
 * changes it (a `data-condition-field` there), so the value opens it.
 */
export type SummaryItem = { key: string; text: string; field?: string };

/** "vs S&P 500" and "Sector auto" as the result was run; null means not compared. */
export function referenceSummary(benchmark: string | null, sector: string | null): SummaryItem[] {
  const sectorName = sector === "auto" || sector === "industry_group"
    ? i18n.t(`ui.analysis.summary.sector_${sector}`) : sector;
  return [
    { key: "benchmark", field: "benchmark", text: benchmark
      ? i18n.t("ui.analysis.summary.benchmark", { name: benchmarkName(benchmark) })
      : i18n.t("ui.analysis.summary.no_benchmark") },
    { key: "sector", field: "sector", text: sectorName
      ? i18n.t("ui.analysis.summary.sector", { name: sectorName })
      : i18n.t("ui.analysis.summary.no_sector") },
  ];
}

/** Opens the drawer at a field (null: the drawer itself); focus returns to `opener`. */
type OpenAt = (field: string | null, opener: HTMLElement) => void;
const DrawerOpener = createContext<OpenAt | null>(null);

const FOCUSABLE = "input:not([type=hidden]):enabled, select:enabled, textarea:enabled, "
  + "button:enabled, [href]";

/** The control of a drawer field to focus: its current choice, else its first control. */
function fieldControl(root: HTMLElement, field: string) {
  const node = root.querySelector<HTMLElement>(`[data-condition-field="${CSS.escape(field)}"]`);
  if (!node || node.matches(FOCUSABLE)) return node;
  return node.querySelector<HTMLElement>(
    '[data-chosen], [aria-pressed="true"], input:checked, [aria-selected="true"] button, [data-field-focus]',
  ) ?? node.querySelector<HTMLElement>(FOCUSABLE);
}

/**
 * The conditions of a result in one line: its name when it has one, its tickers as a field to
 * edit and run in place, and each other value as a button that opens the drawer at its own field.
 * ``before`` and ``after`` stand around the button that opens all the conditions, ``aside`` at the
 * end of the line. Until the result has loaded nothing opens or runs, so the drawer never shows
 * conditions other than the result's. Only inside a folded AnalysisLayout.
 */
export function ConditionSummary({ title, items, ready, failed = false, tickers, before, after, aside }: {
  title?: ReactNode;
  items: SummaryItem[];
  ready: boolean;
  /** The result could not be read: no conditions are on their way. */
  failed?: boolean;
  tickers?: SummaryTickerSpec & { opens?: string | true };
  /** At the start of the line (such as the saved events). */
  before?: ReactNode;
  /** Right after the button that opens all the conditions (such as "restore last"). */
  after?: ReactNode;
  aside?: ReactNode;
}) {
  const { t } = useTranslation();
  const openAt = useContext(DrawerOpener);
  const opens = tickers?.opens;
  return (
    <div data-condition-summary className="min-w-0 space-y-2">
      {title && <h2 className="text-block font-semibold">{title}</h2>}
      <FilterRow label={t("ui.analysis.summary.label")}
        lead={<>
          {before}
          {tickers && (
            <SummaryTickers spec={tickers} ready={ready} onDone={opens
              ? (field) => openAt?.(opens === true ? null : opens, field) : undefined} />
          )}
        </>}
        facets={<>
          {/* The conditions on their way keep room for them, so the buttons after them stay about in place. */}
          {!ready && !failed && !items.length && [0, 1].map((item) => <Skeleton key={item} className="h-control w-28 rounded-control" />)}
          {items.map((item) => (
            <SummaryValue key={item.key} item={item} ready={ready}
              onOpen={(from) => openAt?.(item.field!, from)} />
          ))}
          <SheetTrigger asChild>
            <Button type="button" size="control" variant="outline" data-edit-conditions
              aria-disabled={!ready || undefined}
              onClick={(event) => { if (!ready) event.preventDefault(); }}
              className={WAITING}>
              <SlidersHorizontal />
              {t("ui.analysis.summary.edit")}
            </Button>
          </SheetTrigger>
          {after}
        </>}
        end={aside} />
    </div>
  );
}

// Still reached by the keyboard while it waits, unlike a disabled button.
const WAITING = "aria-disabled:cursor-default aria-disabled:opacity-50";

/** A summary value: a button to its drawer field when it has one, else plain text. */
function SummaryValue({ item, ready, onOpen }: {
  item: SummaryItem; ready: boolean; onOpen: (from: HTMLElement) => void;
}) {
  const { t } = useTranslation();
  if (!item.field) return (
    <span title={item.text} data-summary-item={item.key}
      className="max-w-full truncate text-table text-muted-foreground">{item.text}</span>
  );
  return (
    <Chip label={item.text} menu data-summary-item={item.key} aria-haspopup="dialog"
      aria-disabled={!ready || undefined}
      title={t("ui.analysis.summary.edit_item", { value: item.text })}
      onClick={(event) => { if (ready) onOpen(event.currentTarget); }}
      className={WAITING} />
  );
}

/**
 * Shared frame of the studies on the page skeleton: the section's head with the time of the data
 * and the actions, the line of conditions (``filters``), what goes wrong or is under way
 * (``notice``), the answer, a row that stays in view (``bar``), then the blocks (``Cell``s).
 * Without a result the conditions stand in the middle of the page; once one is shown (folded)
 * they open from the line of conditions in a drawer on the right. ``status`` is shown at the top
 * of the drawer (work started from it, and its errors) and ``foot`` stays at its bottom.
 * A page that puts everything in ``children`` without ``filters`` gets one block over the whole width.
 */
export function AnalysisLayout({
  conditions, folded = false, editing = false, onEditingChange, status, foot,
  time, actions, filters, notice, answer, bar, children,
}: {
  conditions: ReactNode;
  folded?: boolean;
  editing?: boolean;
  onEditingChange?: (open: boolean) => void;
  status?: ReactNode;
  foot?: ReactNode;
  time?: ReactNode;
  actions?: ReactNode;
  filters?: ReactNode;
  notice?: ReactNode;
  answer?: ReactNode;
  bar?: ReactNode;
  children?: ReactNode;
}) {
  const { t } = useTranslation();
  const wasFolded = useRef(folded);
  const target = useRef<string | null>(null);
  const opener = useRef<HTMLElement | null>(null);
  const openAt: OpenAt = (field, from) => {
    target.current = field;
    opener.current = from;
    onEditingChange?.(true);
  };
  useEffect(() => {
    // The form's focus leaves with it when a result replaces it; hand it to the summary button.
    if (folded && !wasFolded.current && document.activeElement === document.body) {
      document.querySelector<HTMLElement>("[data-edit-conditions]")?.focus();
    }
    // Leaving the result closes the drawer, so it does not reopen when history returns to it.
    if (!folded) onEditingChange?.(false);
    wasFolded.current = folded;
  }, [folded]); // eslint-disable-line react-hooks/exhaustive-deps
  const head = <SectionHead time={time} actions={actions} />;
  if (!folded) return (
    <StudyLayout head={head} notice={notice}
      start={<Card id="conditions" title={t("ui.analysis.conditions")}>{conditions}</Card>}
      startAside={children} />
  );
  return (
    <Sheet open={editing} onOpenChange={onEditingChange}>
      <DrawerOpener.Provider value={openAt}>
        <StudyLayout head={head} filters={filters} notice={notice} answer={answer} bar={bar}>
          {filters ? children
            : <Cell span={12}><div className="min-w-0 space-y-4">{children}</div></Cell>}
        </StudyLayout>
      </DrawerOpener.Provider>
      {/* Focus enters the field asked for, else the drawer itself, so an info tip at its top
          does not pop open; it returns to the value or field that opened the drawer. */}
      <SheetContent data-conditions-drawer aria-describedby={undefined} width="25rem"
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          const drawer = event.currentTarget as HTMLElement;
          const field = target.current ? fieldControl(drawer, target.current) : null;
          target.current = null;
          field?.focus();
          if (document.activeElement !== field) drawer.focus();
        }}
        onCloseAutoFocus={(event) => {
          const from = opener.current;
          opener.current = null;
          if (!from?.isConnected) return;
          event.preventDefault();
          from.focus();
        }}
        className="gap-0 p-0 outline-none">
        <SheetHeader className="border-b px-block-x py-4 pr-14">
          <SheetTitle className="text-block font-semibold">{t("ui.analysis.conditions")}</SheetTitle>
        </SheetHeader>
        <div className="min-h-0 flex-1 overflow-y-auto px-block-x py-block-y">
          {status && <div className="mb-4 space-y-2 border-b pb-3">{status}</div>}
          {conditions}
        </div>
        {foot && <div className="border-t px-block-x py-3">{foot}</div>}
      </SheetContent>
    </Sheet>
  );
}

/**
 * The conditions panel for a guest without an identity: an analysis is opened by its link,
 * not started.
 */
export function ReadOnlyConditions() {
  const { t } = useTranslation();
  return <p data-read-only-conditions className="text-table text-muted-foreground">{t("ui.guest.analysis_read_only")}</p>;
}
