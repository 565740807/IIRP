import {
  Component, useEffect, useRef, useSyncExternalStore, type ErrorInfo, type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";
import { RefreshCw, X } from "lucide-react";
import {
  isChunkLoadError, newerBuild, recoverChunk, reloadPending, subscribeServerBuild,
  type ChunkRecovery,
} from "@/lib/staleBundle";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";

/** Where a dialog that failed to open shows the prompt. */
export const OVERLAY_PROMPT =
  "fixed top-1/2 left-1/2 z-50 w-96 -translate-x-1/2 -translate-y-1/2 shadow-lg";
/** Where the task drawer shows the prompt when it failed to open. */
export const DRAWER_PROMPT = "fixed top-16 right-4 z-50 w-96 shadow-lg";

function reload() {
  window.location.reload();
}

/**
 * What a failed part of the page shows: a refresh button and, as the title, that the page
 * was updated when the server confirms it (a chunk gone, or another build) or that this
 * part failed otherwise. A prompt that can be dismissed (a dialog's) takes the focus and
 * closes with Escape.
 */
export function RefreshPrompt({ updated = false, onDismiss, className }: {
  updated?: boolean;
  onDismiss?: () => void;
  className?: string;
}) {
  const { t } = useTranslation();
  const newer = useSyncExternalStore(subscribeServerBuild, () => newerBuild());
  const refresh = useRef<HTMLButtonElement>(null);
  const dismiss = useRef(onDismiss);
  dismiss.current = onDismiss;
  const dismissible = onDismiss != null;
  useEffect(() => {
    if (!dismissible) return;
    refresh.current?.focus();
    const close = (event: KeyboardEvent) => {
      if (event.key === "Escape") dismiss.current?.();
    };
    document.addEventListener("keydown", close);
    return () => document.removeEventListener("keydown", close);
  }, [dismissible]);
  return (
    <section
      role="alert"
      data-refresh-prompt
      className={cn("rounded-lg border bg-card px-6 py-10 text-center", className)}
    >
      <RefreshCw className="mx-auto size-8 text-muted-foreground" strokeWidth={1.3} aria-hidden />
      <h2 className="mt-2 text-base font-semibold">
        {t(updated || newer ? "ui.stale.title" : "ui.stale.failed_title")}
      </h2>
      <p className="mx-auto mt-1 max-w-xl text-sm text-muted-foreground">
        {t("ui.stale.description")}
      </p>
      <div className="mt-3 flex justify-center gap-2">
        <Button ref={refresh} size="sm" onClick={reload}>
          <RefreshCw />
          {t("ui.stale.refresh")}
        </Button>
        {onDismiss && (
          <Button size="sm" variant="outline" onClick={onDismiss}>
            <X />
            {t("ui.stale.close")}
          </Button>
        )}
      </div>
    </section>
  );
}

type BoundaryProps = {
  children: ReactNode;
  /** A new value (the route, an overlay being opened) renders the children again. */
  resetKey?: unknown;
  /** A dialog's prompt: it closes, and floats over the page from document.body. */
  onDismiss?: () => void;
  className?: string;
};
type BoundaryState = {
  failed: boolean;
  resetKey: unknown;
  /** For a chunk that failed to load: what the server says, or "checking" until it does. */
  chunk: ChunkRecovery | "checking" | null;
};

/**
 * Keeps a rendering error inside the part that failed, so the rest of the application stays
 * usable. A chunk that fails to load reloads the page once when the server confirms an
 * update. A dialog's prompt renders into document.body: the header's backdrop filter would
 * otherwise position it against the header instead of the viewport.
 */
export class RecoveryBoundary extends Component<BoundaryProps, BoundaryState> {
  state: BoundaryState = { failed: false, resetKey: this.props.resetKey, chunk: null };

  static getDerivedStateFromError(error: unknown) {
    return { failed: true, chunk: isChunkLoadError(error) ? "checking" : null };
  }

  static getDerivedStateFromProps(props: BoundaryProps, state: BoundaryState) {
    if (Object.is(props.resetKey, state.resetKey)) return null;
    return { failed: false, resetKey: props.resetKey, chunk: null };
  }

  componentDidCatch(error: unknown, _info: ErrorInfo) {
    void recoverChunk(error)?.then((chunk) => {
      if (this.state.chunk === "checking") this.setState({ chunk });
    });
  }

  render() {
    if (!this.state.failed) return this.props.children;
    const { chunk } = this.state;
    // Asking the server, or reloading for a missing chunk: the prompt would only flash.
    if (chunk === "checking" || chunk === "reloading" || reloadPending()) return null;
    const { onDismiss, className } = this.props;
    const prompt = (
      <RefreshPrompt updated={chunk === "updated"} onDismiss={onDismiss} className={className} />
    );
    return onDismiss ? createPortal(prompt, document.body) : prompt;
  }
}

/** A one-line notice once the server reports a build newer than this tab's. */
export function NewVersionNotice() {
  const { t } = useTranslation();
  const changed = useSyncExternalStore(subscribeServerBuild, () => newerBuild());
  if (!changed) return null;
  return (
    <div
      role="status"
      data-new-version
      className="flex items-center justify-center gap-3 border-b bg-muted px-6 py-1.5 text-sm"
    >
      <span>{t("ui.stale.new_version")}</span>
      <Button size="xs" variant="outline" onClick={reload}>
        <RefreshCw />
        {t("ui.stale.refresh")}
      </Button>
    </div>
  );
}
