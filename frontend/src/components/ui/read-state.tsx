import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { readFailure } from "@/lib/readFailure";
import { cn } from "@/lib/utils";
import { Skeleton } from "@/components/ui/skeleton";
import {
  EmptyState, LoadingState, RefreshError, RetryButton, type Attempts,
} from "@/components/ui/states";

/** What a block needs of a useQuery result. */
export type Read<T> = Attempts & {
  data: T | undefined;
  error: Error | null;
  isFetching: boolean;
  refetch: () => unknown;
};

/** Why there is nothing and what to do next. */
export type Nothing = { title: ReactNode; reason?: ReactNode; action?: ReactNode };

const LINES = ["w-full", "w-4/5", "w-full", "w-3/5"];
const ROWS = 6;

function Placeholder({ shape }: { shape: "lines" | "list" | "chart" }) {
  if (shape === "chart") return <Skeleton className="min-h-48 w-full flex-1 rounded-control" />;
  if (shape === "lines") return (
    <div className="grid gap-3 py-1.5">
      {LINES.map((width, line) => <Skeleton key={line} className={cn("h-3.5", width)} />)}
    </div>
  );
  return (
    <div>
      {Array.from({ length: ROWS }, (_, row) => (
        <div key={row} className="flex h-row-list items-center gap-4 border-b">
          <Skeleton className="h-3.5 w-12" />
          <Skeleton className="h-3.5 flex-1" />
          <Skeleton className="h-3.5 w-16" />
        </div>
      ))}
    </div>
  );
}

const CENTERED = "grid min-h-32 place-content-center justify-items-center";

function Said({ title, reason, action, className }: Nothing & { className: string }) {
  return (
    <EmptyState compact className={className} action={action}
      title={<span className="text-body font-semibold">{title}</span>}
      reason={reason && <span className="text-table">{reason}</span>} />
  );
}

/**
 * A block's content in the state its read is in: a placeholder in its shape while it is read, why
 * it could not be read with a retry, why there is nothing, or the content. A refresh that fails
 * leaves the content, with a line above it; only an answer that it is gone replaces it.
 */
export function ReadState<T>({
  read, children, skeleton = "lines", empty, pending = false, errorTitle, fill = false, className,
}: {
  read: Read<T>;
  children: (data: T) => ReactNode;
  /** The placeholder, as tall as the content: a ready shape, or its own. */
  skeleton?: "lines" | "list" | "chart" | Exclude<ReactNode, string>;
  empty?: (data: T) => Nothing | false | null | undefined;
  /** The answer is there but the server is still getting what it is about: not "nothing" yet. */
  pending?: boolean;
  errorTitle?: ReactNode;
  /** Take the whole body of the block. */
  fill?: boolean;
  className?: string;
}) {
  const { t } = useTranslation();
  const failure = readFailure(read);
  const { data } = read;
  const retry = () => void read.refetch();
  const box = cn(CENTERED, fill && "h-full flex-1", className);
  if (failure) return (
    <div role="alert" data-block-error className={cn("flex flex-col", fill && "flex-1")}>
      <Said className={box} title={errorTitle ?? t("ui.state.failed")}
        reason={failure.message}
        action={<RetryButton size="control" retry={retry} retrying={read.isFetching} />} />
    </div>
  );
  if (data === undefined || pending) return (
    <LoadingState read={read} fill={fill} className={className}>
      {typeof skeleton === "string" ? <Placeholder shape={skeleton as "lines"} /> : skeleton}
    </LoadingState>
  );
  const nothing = empty?.(data);
  return (
    <>
      {read.error && (
        <div role="status"
          className="mb-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-caption">
          <RefreshError error={read.error} className="text-destructive" />
          <RetryButton size="control" retry={retry} retrying={read.isFetching} />
        </div>
      )}
      {nothing ? <Said className={box} {...nothing} /> : children(data)}
    </>
  );
}
