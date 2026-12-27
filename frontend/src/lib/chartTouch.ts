import { useSyncExternalStore } from "react";

const COARSE = "(pointer: coarse)";

function subscribe(change: () => void) {
  const query = window.matchMedia(COARSE);
  query.addEventListener("change", change);
  return () => query.removeEventListener("change", change);
}

/**
 * Whether the main pointer is a finger. It follows the device: a tablet that gains a trackpad
 * reports a fine pointer and gets the mouse behaviour back.
 */
export function useCoarsePointer() {
  return useSyncExternalStore(subscribe, () => window.matchMedia(COARSE).matches, () => false);
}

/**
 * A chart's zoom inside the plot. Under a finger a one-finger drag is left to the page, so a
 * swipe that starts on the chart scrolls it; two fingers zoom and the slider pans. A mouse
 * drags the zoomed stretch and the wheel zooms, as before.
 */
export function insideZoom(coarse: boolean) {
  return { type: "inside" as const, moveOnMouseMove: !coarse, preventDefaultMouseMove: !coarse };
}
