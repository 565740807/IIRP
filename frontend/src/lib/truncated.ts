import type { MouseEvent } from "react";

/**
 * Text cut off by ``truncate`` shows in full on hover, so no cell has to set
 * its own title. A title the cell set itself is left alone.
 */
export function revealTruncated(event: MouseEvent) {
  const element = (event.target as Element).closest<HTMLElement>(".truncate");
  if (!element) return;
  const automatic = "autoTitle" in element.dataset;
  if (element.title && !automatic) return;
  if (element.scrollWidth > element.clientWidth) {
    element.title = element.textContent ?? "";
    element.dataset.autoTitle = "";
  } else if (automatic) {
    element.removeAttribute("title");
    delete element.dataset.autoTitle;
  }
}
