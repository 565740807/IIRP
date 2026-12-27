import { useRef } from "react";

/**
 * Handlers for a window's content that give the keyboard focus back to where it was when the
 * window opened. Radix gives it back only to the window's own trigger, and one opened by code has
 * none. A caller's own handlers come first and may prevent the default as usual.
 */
export function useFocusBack({ onOpenAutoFocus, onCloseAutoFocus }: {
  onOpenAutoFocus?: (event: Event) => void;
  onCloseAutoFocus?: (event: Event) => void;
}) {
  const back = useRef<Element | null>(null);
  return {
    onOpenAutoFocus: (event: Event) => {
      back.current = document.activeElement;
      onOpenAutoFocus?.(event);
    },
    onCloseAutoFocus: (event: Event) => {
      onCloseAutoFocus?.(event);
      const last = back.current;
      if (event.defaultPrevented || !(last instanceof HTMLElement) || last === document.body
        || !last.isConnected) return;
      event.preventDefault();
      last.focus();
    },
  };
}
