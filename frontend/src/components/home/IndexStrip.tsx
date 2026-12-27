import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { Moon } from "lucide-react";
import { Link, useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import NumberFlow from "@number-flow/react";
import { locale, tm } from "@/i18n";
import { useFlash } from "@/lib/flash";
import { directionClass, formatSigned } from "@/lib/format";
import { useNightEtfs, useStripQuotes, type Quote } from "@/lib/marketStrip";
import { sourceContext } from "@/lib/navigation";
import { overnightTrade, type Overnight } from "@/lib/overnight";
import { usePageWide } from "@/lib/pageWidth";
import { cn } from "@/lib/utils";
import { useWatchBoard } from "@/lib/watchlist";
import { ReadState } from "@/components/ui/read-state";
import { Skeleton } from "@/components/ui/skeleton";
import { Sparkline } from "@/components/ui/sparkline";

const TWO = { minimumFractionDigits: 2, maximumFractionDigits: 2 } as const;
// The narrowest tile that holds a five-digit index, and one with its line beside it, for a mouse;
// a finger's larger type takes as much more (`scale`).
const TILE = 108;
const WITH_LINE = 152;
const TYPE = 20;
const GAP = 16;
// The instruments shown unless the settings choose others.
const USUAL = 8;

/** The change: percent and points, or basis points for a yield; why there is none. */
function Change({ quote }: { quote: Quote }) {
  const { t } = useTranslation();
  if (quote.kind === "yield" && quote.change_bp != null) return (
    <span className={cn("tabular-nums", directionClass(quote.change_bp))}>
      {t("ui.market.bp", { value: formatSigned(quote.change_bp, 1) })}</span>
  );
  if (quote.kind === "yield" || quote.change_percent == null) return (
    <span className="truncate text-muted-foreground">
      {quote.freshness === "missing" ? tm(quote.reason) : t("ui.market.no_change")}</span>
  );
  return <>
    <span className={cn("tabular-nums", directionClass(quote.change_percent))}>
      <NumberFlow value={quote.change_percent / 100} locales={locale()}
        format={{ style: "percent", signDisplay: "exceptZero", ...TWO }} />
    </span>
    {quote.change != null && (
      // On the line only where there is room for it; the instrument's page has it too.
      <span className={cn("tabular-nums", directionClass(quote.change))}
        data-layout-ok="out of sight on purpose where the line is too short">
        <NumberFlow value={quote.change} locales={locale()} format={{ signDisplay: "exceptZero", ...TWO }} />
      </span>
    )}
  </>;
}

/** Under the S&P 500 and the Nasdaq-100 in the overnight hours: their ETF's latest overnight
 * trade; the indexes themselves are not computed overnight. */
function NightLine({ etf }: { etf: [string, Overnight | null | undefined] }) {
  const trade = overnightTrade(etf[1]);
  if (!trade) return null;
  return (
    <span className="flex items-baseline gap-1.5 whitespace-nowrap" title={trade.title} data-strip-overnight={etf[0]}>
      <span className="inline-flex items-center gap-1 text-muted-foreground">
        <Moon className="size-2.5 self-center" aria-hidden />{etf[0]}</span>
      <span className={cn("tabular-nums", trade.tone)}>{trade.change}</span>
    </span>
  );
}

const LINE = "flex h-[1lh] items-center";

/** The lines of a tile, each as tall whether its number has come or not. */
function Lines({ name, value, change, line, children }: {
  name: ReactNode; value: ReactNode; change: ReactNode; line?: ReactNode; children?: ReactNode;
}) {
  return <>
    <span className="flex items-center gap-2">
      <span className="min-w-0 flex-1">
        <span className={cn(LINE, "gap-1.5 text-caption text-muted-foreground")}>{name}</span>
        <span className={cn(LINE, "text-heading font-semibold tracking-tight tabular-nums")}>{value}</span>
      </span>
      {line}
    </span>
    <span className={cn(LINE, "flex-wrap gap-x-2 overflow-hidden text-caption",
      // The animated numbers keep to their line, level with the plain ones.
      "[--number-flow-mask-height:0px]")}>{change}</span>
    {children && <span className="text-caption">{children}</span>}
  </>;
}

function Tile({ quote, updating, drawn, etf }: {
  quote: Quote; updating: boolean; drawn: boolean; etf?: [string, Overnight | null | undefined];
}) {
  const { t } = useTranslation();
  const location = useLocation();
  const flash = useFlash(quote.value);
  return (
    <Link to={`/market/${encodeURIComponent(quote.symbol)}`} state={sourceContext(location)}
      data-index-tile={quote.symbol}
      className={cn("block min-w-0 rounded-control outline-none transition-colors duration-1000",
        "hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring",
        flash === "up" && "bg-up-flash duration-pop", flash === "down" && "bg-down-flash duration-pop")}>
      <Lines
        name={<>
          <span className="truncate" title={tm(quote.name)}>{tm(quote.short_name ?? quote.name)}</span>
          {quote.freshness === "delayed" && !updating && (
            <span role="img" className="size-1.5 shrink-0 rounded-full bg-warn motion-safe:animate-breathe"
              aria-label={t("ui.market.delayed")} />
          )}
        </>}
        value={quote.value == null ? <span className="font-normal text-muted-foreground">—</span> : (
          <NumberFlow value={quote.value} locales={locale()} format={TWO}
            suffix={quote.kind === "yield" ? "%" : undefined} />
        )}
        change={<Change quote={quote} />}
        line={drawn && <Sparkline values={quote.trend?.closes ?? []} width={52} height={30} />}>
        {etf && <NightLine etf={etf} />}
      </Lines>
    </Link>
  );
}

/** How many tiles go in a row: all of them, or as few rows of the same length as hold them. */
export function rowLength(count: number, width: number, scale = 1) {
  for (let rows = 1; rows < count; rows += 1) {
    const columns = Math.ceil(count / rows);
    if ((width + GAP) / columns - GAP >= TILE * scale) return columns;
  }
  return 1;
}

/**
 * The instruments chosen in the settings, each with its value, its change and its last forty
 * closes as a small line, leading to its page; index futures only outside US stock hours, while
 * they trade. A wide page shows every tile, in more rows when one is too short; on a narrow one
 * they stay in one row that scrolls sideways.
 */
export function IndexStrip() {
  const { t } = useTranslation();
  const { query, quotes, updating } = useStripQuotes();
  const night = useNightEtfs(useWatchBoard(false).data?.period === "overnight");
  const wide = usePageWide();
  const row = useRef<HTMLElement>(null);
  const [{ width, scale }, setRoom] = useState({ width: 0, scale: 1 });
  useLayoutEffect(() => {
    const box = row.current;
    if (!box) return;
    const measure = () => setRoom({ width: box.clientWidth,
      scale: parseFloat(getComputedStyle(box).fontSize) / TYPE || 1 });
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(box);
    return () => observer.disconnect();
  }, []);
  const count = query.isPending ? USUAL : quotes.length;
  const columns = width ? rowLength(count, width, scale) : count;
  const drawn = !wide || (width + GAP) / columns - GAP >= WITH_LINE * scale;
  const grid = (tiles: ReactNode) => (
    <div className={cn("grid gap-x-4 gap-y-2", !wide && "no-scrollbar grid-flow-col overflow-x-auto")}
      style={wide ? { gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` }
        : { gridAutoColumns: `${WITH_LINE * scale}px` }}>
      {tiles}
    </div>
  );
  return (
    <section ref={row} aria-label={t("ui.market.label")} data-index-strip className="text-heading">
      <ReadState read={query} skeleton={grid(Array.from({ length: USUAL }, (_, index) => (
        <div key={index}>
          <Lines name={<Skeleton className="h-3 w-16" />} value={<Skeleton className="h-5 w-20" />}
            change={<Skeleton className="h-3 w-12" />} />
        </div>
      )))}>
        {() => grid(quotes.map((quote) => (
          <Tile key={quote.symbol} quote={quote} updating={updating} drawn={drawn} etf={night(quote.symbol)} />
        )))}
      </ReadState>
    </section>
  );
}
