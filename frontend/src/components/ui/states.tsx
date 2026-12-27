import { useEffect, useState, useSyncExternalStore, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { AlertTriangle, Inbox, RotateCcw } from "lucide-react";
import { databaseBusy } from "@/lib/busy";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";

/**
 * Loading, empty and error states shared by every page: skeletons that hold
 * the final layout's height (nothing jumps when data arrives), progress for
 * work that takes longer than a skeleton should, an empty state that says why
 * and what to do next, and an error state that says what to do.
 */
export function TableSkeleton({ rows = 8, columns = 6, className, read }: {
  rows?: number;
  columns?: number;
  className?: string;
  /** The read it waits for: after a second the table says it is loading (``LoadingState``). */
  read?: Attempts;
}) {
  const { t } = useTranslation();
  const table = (
    <div className={cn("overflow-hidden rounded-lg border bg-card", !read && className)}
      {...(read ? {} : { "aria-busy": true, role: "status", "aria-label": t("ui.loading") })}>
      <div className="flex gap-4 border-b px-3 py-2.5">
        {Array.from({ length: columns }, (_, index) => <Skeleton key={index} className={cn("h-3", index ? "w-14" : "w-28")} />)}
      </div>
      {Array.from({ length: rows }, (_, row) => (
        <div key={row} className="flex items-center gap-4 border-b px-3 py-2.5 last:border-b-0">
          {Array.from({ length: columns }, (_, index) => <Skeleton key={index} className={cn("h-3.5", index ? "w-14" : "w-40")} />)}
        </div>
      ))}
    </div>
  );
  return read ? <LoadingState read={read} className={className}>{table}</LoadingState> : table;
}

export function BlockSkeleton({ height = "h-64", className }: { height?: string; className?: string }) {
  return <LoadingState className={cn("w-full", height, className)}>
    <Skeleton className="h-full w-full rounded-lg" />
  </LoadingState>;
}

/** True once ``delay`` milliseconds have passed since the component mounted. */
function useElapsed(delay: number) {
  const [elapsed, setElapsed] = useState(delay <= 0);
  useEffect(() => {
    if (delay <= 0) return;
    const timer = window.setTimeout(() => setElapsed(true), delay);
    return () => window.clearTimeout(timer);
  }, [delay]);
  return elapsed;
}

const STILL = "(prefers-reduced-motion: reduce)";

/** Whether the reader asked for less motion; placeholders then stand still. */
export function useReducedMotion() {
  return useSyncExternalStore((change) => {
    const query = window.matchMedia(STILL);
    query.addEventListener("change", change);
    return () => query.removeEventListener("change", change);
  }, () => window.matchMedia(STILL).matches);
}

// A wait this long says it is loading; without motion it says so at once.
export const LOADING_NOTE_MS = 1_000;

// Filling a block's body: its whole height beside other blocks, its own when stacked.
const FILL = "min-h-full flex-1";

/** The part of a read a waiting block needs: how many tries failed so far, and why. */
export type Attempts = { failureCount: number; failureReason: unknown };

/**
 * A block waiting for its data: ``children`` is a placeholder in the shape of its content
 * (with the moving sweep), and over it, after a second or at once without motion, a short
 * line that it is loading, or, while a busy database is being asked again, which retry this
 * is. Only the failure after the last retry is an error (``BlockError``). With ``fill`` it
 * takes the block's whole body, so a waiting block is never empty.
 */
export function LoadingState({ read, fill = false, children, className }: {
  read?: Attempts;
  /** Take the whole body of the block it waits in. */
  fill?: boolean;
  children: ReactNode;
  className?: string;
}) {
  const { t } = useTranslation();
  const late = useElapsed(LOADING_NOTE_MS);
  const still = useReducedMotion();
  const retry = read && databaseBusy(read.failureReason) ? read.failureCount : 0;
  const note = retry ? t("ui.wait.busy", { attempt: retry })
    : late || still ? t("ui.wait.loading") : null;
  return (
    <div data-loading={retry ? "busy" : "loading"} role="status" aria-busy
      aria-label={note ?? t("ui.loading")}
      className={cn("relative flex flex-col", fill && FILL, className)}>
      {children}
      {note && <span data-loading-note title={note} className={cn("absolute top-1/2 left-1/2",
        "max-w-[calc(100%-1rem)] -translate-x-1/2 -translate-y-1/2 truncate rounded-full border",
        "bg-card px-2.5 py-0.5 text-xs whitespace-nowrap text-muted-foreground shadow-sm")}>
        {note}</span>}
    </div>
  );
}

/** A block's failed read, centered in the room its content takes, with a retry. */
export function BlockError({ fill = false, className, ...props }:
  ErrorProps & { fill?: boolean }) {
  return (
    <div data-block-error className={cn("flex flex-col justify-center", fill && FILL,
      className)}>
      <ErrorState compact {...props} />
    </div>
  );
}

type ProgressProps = {
  label: ReactNode;
  action?: ReactNode;
  after?: number;
  children?: ReactNode;
  className?: string;
};

/** A thin bar for work in progress; without a known total it moves instead of filling. */
export function ProgressBar({ done, total }: { done?: number | null; total?: number | null }) {
  const share = total != null && total > 0 && done != null ? Math.min(done / total, 1) : null;
  return (
    <div className="relative h-1 overflow-hidden rounded-full bg-secondary">
      {share != null ? (
        <div className="absolute inset-y-0 left-0 rounded-full bg-primary transition-[width]"
          style={{ width: `${share * 100}%` }} />
      ) : (
        <div className={cn("progress-unknown absolute inset-0 origin-left bg-primary/70",
          "motion-safe:animate-[progress_1.6s_ease-in-out_infinite]")} />
      )}
    </div>
  );
}

/**
 * Work that may take a while: the skeleton given as ``children`` holds the
 * layout first; after ``after`` milliseconds a card appears above it with what
 * is happening, a moving bar and an optional action such as a retry. The
 * skeleton stays, so the page keeps its height.
 */
export function ProgressState(props: ProgressProps) {
  const { label, action, after = 10_000, children, className } = props;
  const elapsed = useElapsed(after);
  if (!elapsed) return <>{children}</>;
  return <div className="space-y-3">
    <div role="status" aria-live="polite"
      className={cn("space-y-2 rounded-lg border bg-card px-4 py-3 text-sm", className)}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="font-medium">{label}</span>
        {action && <span className="ml-auto">{action}</span>}
      </div>
      <ProgressBar />
    </div>
    {children}
  </div>;
}

/** Why nothing is shown and the next step, as an action or a sentence; ``compact`` fits a card. */
export function EmptyState({ title, reason, action, compact = false, className }: {
  title: ReactNode;
  reason?: ReactNode;
  action?: ReactNode;
  compact?: boolean;
  className?: string;
}) {
  return (
    <div className={cn("text-center", compact ? "px-3 py-5"
      : "rounded-lg border border-dashed bg-card px-6 py-10", className)}>
      {!compact && (
        <Inbox className="mx-auto size-8 text-muted-foreground" strokeWidth={1.3} aria-hidden />
      )}
      <p className={cn("text-sm font-medium", !compact && "mt-2")}>{title}</p>
      {reason && <p className="mx-auto mt-1 max-w-xl text-sm text-muted-foreground">{reason}</p>}
      {action && <div className="mt-3">{action}</div>}
    </div>
  );
}

export function RetryButton({ retry, retrying = false, size = "xs", label }: {
  retry: () => void;
  retrying?: boolean;
  /** "control": as high as the shared components' controls, for a mouse or for fingers. */
  size?: "xs" | "control";
  /** What is done again, when "Retry" does not say it. */
  label?: string;
}) {
  const { t } = useTranslation();
  return (
    <Button size={size} variant="outline" onClick={retry} disabled={retrying} className="shrink-0">
      <RotateCcw />
      {label ?? t("ui.view.retry")}
    </Button>
  );
}

type ErrorProps = {
  error: { message: string } | string;
  hint?: ReactNode;
  detail?: string;
  retry?: () => void;
  retrying?: boolean;
  compact?: boolean;
  className?: string;
};

/**
 * An error with the reason, what to do about it, and a retry when one helps.
 * ``detail`` keeps the server's technical reason on hover.
 */
export function ErrorState(props: ErrorProps) {
  const { error, hint, detail, retry, retrying = false, compact = false, className } = props;
  const { t } = useTranslation();
  const message = typeof error === "string" ? error : error.message;
  return (
    <div role="alert" className={cn("flex items-start gap-2.5 rounded-lg border",
      "border-destructive/30 bg-card text-sm", compact ? "px-3 py-2" : "px-4 py-3", className)}>
      <AlertTriangle className="mt-0.5 size-4 shrink-0 text-destructive" />
      <div className="min-w-0 flex-1">
        <p className="text-destructive" title={detail}>{message}</p>
        <p className="mt-0.5 text-xs text-muted-foreground">{hint ?? t("ui.view.error_hint")}</p>
      </div>
      {retry && <RetryButton retry={retry} retrying={retrying} />}
    </div>
  );
}

/**
 * A background refresh that failed: a database that stayed busy through the quiet retries
 * reads as a short muted note, any other failure as its message in `className`.
 */
export function RefreshError({ error, className }: { error: Error; className: string }) {
  const { t } = useTranslation();
  return databaseBusy(error)
    ? <span data-refresh-busy className="text-muted-foreground">{t("ui.refresh.busy")}</span>
    : <span className={className}>{error.message}</span>;
}
