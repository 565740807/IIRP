import { useLayoutEffect } from "react";

const shown: Record<string, number> = {};

/**
 * Marks ``<body>`` with an attribute until what it returns is called: what lies elsewhere can be
 * styled by it. The style sheet could ask the same with ``body:has(…)``, but then every node added
 * anywhere has the whole page styled again.
 */
function mark(attribute: string) {
  shown[attribute] = (shown[attribute] ?? 0) + 1;
  document.body.toggleAttribute(attribute, true);
  return () => {
    shown[attribute] -= 1;
    if (!shown[attribute]) document.body.removeAttribute(attribute);
  };
}

/** In a dialog's or a sheet's veil, for as long as it is there: motion on the page under it stands
 * still (index.css). A component, as Radix does not hand a ref on through its veil. */
export function Veiled() {
  useLayoutEffect(() => mark("data-veiled"), []);
  return null;
}

/** The ref of a page's own title: the top bar then leaves out the page's name it has for assistive
 * technology. */
export const titled = (node: HTMLElement | null) => node?.closest("main") ? mark("data-titled") : undefined;
