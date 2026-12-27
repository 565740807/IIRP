import { useRef, type MouseEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { XIcon } from "lucide-react";
import { Dialog as DialogPrimitive } from "radix-ui";
import { Dialog, DialogClose, DialogOverlay, DialogPortal, DialogTitle } from "@/components/ui/dialog";
import { IconButton } from "@/components/ui/icon-button";

// What a click on a block must leave alone: links, controls and marks of their own.
const OWN = "a, button, input, select, textarea, label, summary, canvas, [role=button], "
  + "[role=radio], [role=tab], [role=checkbox], [role=switch], [role=img], [role=row], [data-no-zoom]";

/**
 * Whether a click in a block opens its large view: one on the block itself (not one that only
 * passes through it from a dialog it opened), not on a link or control and not the end of
 * selecting text.
 */
export function opensLargeView(event: MouseEvent<HTMLElement>) {
  const target = event.target as Element;
  if (!event.currentTarget.contains(target) || target.closest(OWN)) return false;
  return !window.getSelection()?.toString();
}

/**
 * One block in the middle of the window (at most 1600px wide and 92% of its height), its content
 * scrolling inside and the page under it blurred. The veil, Esc and the close button close it;
 * the keyboard focus then goes back to where it was, whatever opened the view.
 */
export function LargeView({ open, onOpenChange, title, actions, returnFocus, keepOpen = false, children }: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: ReactNode;
  /** Controls beside the title. */
  actions?: ReactNode;
  /** Where the focus goes on closing, when not back where it was (a row chosen in the view). */
  returnFocus?: () => HTMLElement | null | undefined;
  /** A click beside the window does not close it: something in it is not saved yet. */
  keepOpen?: boolean;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const back = useRef<HTMLElement | null>(null);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogPortal>
        <DialogOverlay className="bg-veil-large [--veil-blur:12px]" />
        <DialogPrimitive.Content data-large-view aria-describedby={undefined}
          onInteractOutside={(event) => { if (keepOpen) event.preventDefault(); }}
          onOpenAutoFocus={() => { back.current = document.activeElement as HTMLElement | null; }}
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            const next = returnFocus?.() ?? back.current;
            if (next?.isConnected) next.focus();
          }}
          className={"fixed top-1/2 left-1/2 z-50 flex h-[92dvh] w-[min(96vw,1600px)] "
            + "-translate-x-1/2 -translate-y-1/2 flex-col overflow-hidden rounded-block bg-popover [--list-ground:var(--popover)] "
            + "text-body text-popover-foreground shadow-2xl outline-none duration-pop "
            + "data-open:animate-in data-open:fade-in-0 data-open:zoom-in-95 "
            + "data-closed:animate-out data-closed:fade-out-0"}>
          <header className="flex min-w-0 flex-wrap items-center gap-2 border-b px-block-x py-2">
            <DialogTitle className="text-block font-semibold">{title}</DialogTitle>
            <div className="ml-auto flex min-w-0 flex-wrap items-center justify-end gap-2">
              {actions}
              <DialogClose asChild>
                <IconButton label={t("ui.close")}><XIcon /></IconButton>
              </DialogClose>
            </div>
          </header>
          <div className="flex min-h-0 flex-1 flex-col overflow-auto px-block-x py-block-y">
            {children}
          </div>
        </DialogPrimitive.Content>
      </DialogPortal>
    </Dialog>
  );
}
