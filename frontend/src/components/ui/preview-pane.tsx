import {
  useCallback, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode,
  type RefObject,
} from "react";
import { useTranslation } from "react-i18next";
import { XIcon } from "lucide-react";
import { Dialog as DialogPrimitive } from "radix-ui";
import { cn } from "@/lib/utils";
import { useSettled } from "@/lib/settled";
import {
  Dialog, DialogClose, DialogOverlay, DialogPortal, DialogTitle,
} from "@/components/ui/dialog";
import { IconButton } from "@/components/ui/icon-button";
import { ReadState } from "@/components/ui/read-state";

export type Preview = {
  /** The side sheet is open; beside the list there is none. */
  open: boolean;
  /** Shows the chosen row where there is no room beside the list; a DataList's `onOpen`. */
  show: (row?: unknown, how?: "click" | "enter") => void;
  close: () => void;
  /** For PreviewPane alone. */
  pane: RefObject<HTMLElement | null>;
  beside: RefObject<boolean>;
  goBack: () => void;
  settle: () => void;
};

/**
 * What a list and its PreviewPane share: whether the preview is open, and the way back. A page
 * that keeps the chosen row in its address keeps `open` with it (and hears of `onOpenChange`):
 * then the page opens with the sheet out where there is no room beside the list.
 */
export function usePreview({ open: kept, onOpenChange }: {
  open?: boolean; onOpenChange?: (open: boolean) => void;
} = {}): Preview {
  const [own, setOwn] = useState(false);
  const open = kept ?? own;
  const change = useRef(onOpenChange);
  change.current = onOpenChange;
  const setOpen = useCallback((next: boolean) => {
    setOwn(next);
    change.current?.(next);
  }, []);
  const pane = useRef<HTMLElement>(null);
  const beside = useRef(false);
  const from = useRef<HTMLElement | null>(null);
  const show = useCallback<Preview["show"]>((_row, how) => {
    from.current = document.activeElement as HTMLElement | null;
    if (!beside.current) setOpen(true);
    else if (how === "enter") pane.current?.focus({ preventScroll: true });
  }, []);
  const close = useCallback(() => setOpen(false), []);
  const goBack = useCallback(() => {
    // Opened with the page there was no focus to go back to: the page's list has the row.
    const back = from.current?.isConnected ? from.current
      : document.querySelector<HTMLElement>("[data-list]");
    back?.focus({ preventScroll: true });
  }, []);
  const settle = useCallback(() => setOwn(false), []);
  return useMemo(() => ({ open, show, close, pane, beside, goBack, settle }),
    [open, show, close, goBack, settle]);
}

const WAITING = {
  data: undefined, error: null, isFetching: true, failureCount: 0, failureReason: null,
  refetch: () => undefined,
};

/** The content for one row, made anew for the next, so nothing of a row outlives it. */
function Content({ id, empty, children }: {
  id: string | null; empty?: ReactNode; children: (id: string) => ReactNode;
}) {
  const { value, settled } = useSettled(id);
  return (
    <div key={value} data-preview={settled ? value ?? "" : undefined}
      className="flex min-h-0 flex-1 flex-col overflow-auto [scrollbar-width:thin]">
      {!settled ? <ReadState read={WAITING}>{() => null}</ReadState>
        : value === null ? empty : children(value)}
    </div>
  );
}

/**
 * The chosen row of a list in full: beside the list where the layout shows the pane, and in a
 * sheet from the right where it hides it (`display: none` on it or around it) or with
 * `sheetOnly`. The content is in one of the two at a time. Enter in the list moves into the pane
 * and Escape back; a closed sheet gives the focus back to the list, at the same row.
 */
export function PreviewPane({
  preview, id, label, head, empty, sheetOnly = false, className, children,
}: {
  preview: Preview;
  /** The chosen row; null while there is none. */
  id: string | null;
  /** The sheet's title; beside the list only a screen reader hears it. */
  label: string;
  /** What can be done with the row as a whole, such as opening its page. */
  head?: ReactNode;
  empty?: ReactNode;
  sheetOnly?: boolean;
  className?: string;
  children: (id: string) => ReactNode;
}) {
  const { t } = useTranslation();
  const { open, close, pane, beside, goBack, settle } = preview;
  // Unknown until it is measured, so a sheet never opens for a moment beside its list.
  const [shown, setShown] = useState<boolean | null>(null);
  useLayoutEffect(() => {
    const element = pane.current;
    const measure = () => {
      beside.current = !!element && element.offsetWidth > 0;
      setShown(beside.current);
      // Made wide, an open sheet becomes the pane and stays away when the window narrows again.
      if (beside.current) settle();
    };
    measure();
    if (!element) return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [sheetOnly, pane, beside, settle]);
  const leave = (event: KeyboardEvent) => {
    if (event.key !== "Escape" || event.defaultPrevented) return;
    event.preventDefault();
    goBack();
  };
  const content = <Content id={id} empty={empty}>{children}</Content>;
  return (
    <>
      {!sheetOnly && (
        <aside ref={pane} data-preview-pane data-preview-none={id === null && !empty ? "" : undefined}
          aria-label={label} tabIndex={-1} onKeyDown={leave}
          className={cn("flex min-h-0 min-w-0 flex-col rounded-block bg-card px-block-x py-block-y",
            "outline-none [--list-ground:var(--card)] focus-visible:ring-2",
            "focus-visible:ring-ring", className)}>
          {shown && head && (
            <div className="mb-2 flex flex-wrap items-center justify-end gap-2">{head}</div>
          )}
          {shown && content}
        </aside>
      )}
      <Dialog open={open && shown === false} onOpenChange={(next) => !next && close()}>
        <DialogPortal>
          <DialogOverlay />
          <DialogPrimitive.Content data-preview-sheet aria-describedby={undefined}
            onOpenAutoFocus={(event) => {
              event.preventDefault();
              (event.currentTarget as HTMLElement).focus();
            }}
            onCloseAutoFocus={(event) => { event.preventDefault(); goBack(); }}
            className={cn("fixed inset-y-4 right-4 z-50 flex flex-col",
              "w-[min(400px,calc(100vw-2rem))] rounded-block bg-background px-block-x py-block-y text-body shadow-2xl outline-none",
              "[--list-ground:var(--background)]",
              "duration-panel ease-settle data-open:animate-in data-open:slide-in-from-right",
              "data-closed:animate-out data-closed:slide-out-to-right")}>
            <header className="mb-2 flex items-center gap-2">
              <DialogTitle className="min-w-0 text-block font-semibold">{label}</DialogTitle>
              <div className="ml-auto flex items-center gap-2">
                {head}
                <DialogClose asChild>
                  <IconButton className="-mr-2" label={t("ui.close")}><XIcon /></IconButton>
                </DialogClose>
              </div>
            </header>
            {content}
          </DialogPrimitive.Content>
        </DialogPortal>
      </Dialog>
    </>
  );
}
