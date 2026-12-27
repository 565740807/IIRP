import type { Page } from "@playwright/test";

export type Window = { width: number; height: number; touch?: true };

/**
 * The windows every page must hold together in: either side of each width at which the skeletons
 * (src/components/layout) arrange a page anew, a phone, a split tablet, a tablet held upright and
 * on its side, and a low laptop. `touch`: for fingers, in a context with `hasTouch` and `isMobile`.
 */
export const WINDOWS: readonly Window[] = [
  { width: 375, height: 800 }, { width: 590, height: 820 }, { width: 699, height: 900 },
  { width: 701, height: 900 }, { width: 999, height: 900 }, { width: 1001, height: 900 },
  { width: 1100, height: 900 }, { width: 1359, height: 900 }, { width: 1361, height: 900 },
  { width: 1440, height: 900 }, { width: 2000, height: 1100 }, { width: 2399, height: 1300 },
  { width: 2560, height: 1300 }, { width: 1536, height: 740 },
  { width: 1024, height: 1366, touch: true }, { width: 1180, height: 820, touch: true },
];

/**
 * What does not fit on the page, in words, one entry a place; none on a page that holds together:
 * - "sideways": the whole page scrolls sideways;
 * - "cut": a text goes past its own box, or part of it is behind an edge that hides it (a line
 *   that ends in an ellipsis is not cut: a tap or the pointer shows it in full);
 * - "touching": the texts of two neighbours in a row are over each other, or the cells of a table's
 *   or list's row less than 5px apart;
 * - "two lines": the words of a button, a tab or a part of a switch wrap;
 * - "small": in a window for fingers, something to tap under 40px.
 * Text and controls that are out of sight in a box that scrolls are measured like the others. An
 * element that is right as it is says why: data-layout-ok="…". `within` limits it to a part.
 * What is still there a second later counts.
 */
export async function layoutProblems(page: Page, within = "body"): Promise<string[]> {
  let problems: string[] = [];
  // A panel, a chart or measured rows settle a moment after the window or the page changed.
  for (const wait of [0, 50, 250, 700]) {
    if (wait) await page.waitForTimeout(wait);
    problems = await problemsNow(page, within);
    if (!problems.length) break;
  }
  return problems;
}

const problemsNow = (page: Page, within: string): Promise<string[]> =>
  page.evaluate((selector) => {
    const root = document.querySelector(selector) ?? document.body;
    const found = new Set<string>();
    const words = (element: Element) =>
      (element.textContent?.trim() || element.getAttribute("aria-label") || element.tagName.toLowerCase())
        .replace(/\s+/g, " ").slice(0, 40);
    const say = (what: string, element: Element, more = "") => {
      const place = element.closest("[data-card], [data-slot]:not(button):not(span), [id]");
      const at = place?.getAttribute("data-card") || place?.id || place?.getAttribute("data-slot") || "";
      found.add(`${what} "${words(element)}"${more && ` ${more}`}${at && ` in ${at}`}`);
    };
    const seen = new Map<Element, boolean>();
    /** Drawn, and not let off by itself or what holds it. */
    const counts = (element: Element): boolean => {
      let known = seen.get(element);
      if (known === undefined) {
        const box = element.getBoundingClientRect();
        const style = getComputedStyle(element);
        known = style.display !== "none" && style.visibility !== "hidden" && Number(style.opacity) > 0
          && (style.display === "contents" || box.width > 0 && box.height > 0)
          // What a closed fold holds has a box, but is not drawn.
          && (style.display === "contents" || element.checkVisibility())
          && !element.matches("svg, canvas, .sr-only, [aria-hidden=true], [data-layout-ok]")
          && (!element.parentElement || element === root || counts(element.parentElement));
        seen.set(element, known);
      }
      return known;
    };
    const range = document.createRange();
    const drawn = (node: Node) => { range.selectNodeContents(node); return range.getBoundingClientRect(); };
    const elements = [...root.querySelectorAll("*")].filter(counts);

    const wide = document.documentElement;
    if (wide.scrollWidth > wide.clientWidth + 1) {
      const last = elements.filter((element) => element.getBoundingClientRect().right > wide.clientWidth + 1
        && !elements.some((other) => other !== element && element.contains(other)
          && other.getBoundingClientRect().right > wide.clientWidth + 1))[0];
      say("sideways", last ?? root, `${wide.scrollWidth} in ${wide.clientWidth}`);
    }

    for (const element of elements) {
      for (const node of element.childNodes) {
        if (node.nodeType !== Node.TEXT_NODE || !node.textContent?.trim()) continue;
        const text = drawn(node);
        for (let box: Element | null = element; box && box !== root.parentElement; box = box.parentElement) {
          const style = getComputedStyle(box);
          if (style.display === "inline" || style.display === "contents") continue;
          const edge = box.getBoundingClientRect();
          const [x, y] = [style.overflowX, style.overflowY];
          if (/auto|scroll/.test(x) || /auto|scroll/.test(y)) break;
          if (style.textOverflow === "ellipsis" || style.webkitLineClamp !== "none") break;
          const over = Math.max(text.right - edge.right, edge.left - text.left);
          const below = Math.max(text.bottom - edge.bottom, edge.top - text.top);
          const hides = x !== "visible" || y !== "visible";
          // Wholly behind the edge it is hidden on purpose, for example the longer of two wordings.
          if (hides && (over >= text.width || below >= text.height - 1)) break;
          if (over > 1.5 && (hides || box === element || box.matches("[data-card], button, a, td, th, [role=gridcell]"))) {
            say("cut", element, `by ${Math.round(over)}`);
            break;
          }
          if (hides && below > 3) { say("cut", element, `by ${Math.round(below)} in height`); break; }
          if (hides || style.position === "fixed" || style.position === "absolute") break;
        }
      }
    }

    /** Where the texts within an element show, without what it cuts off or scrolls inside. */
    const shows = (cell: Element) => {
      let all: { top: number; bottom: number; left: number; right: number } | null = null;
      const walker = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT);
      while (walker.nextNode()) {
        const node = walker.currentNode;
        if (!node.textContent?.trim() || !counts(node.parentElement!)) continue;
        let { top, bottom, left, right } = drawn(node);
        for (let box = node.parentElement!; ; box = box.parentElement!) {
          const { overflowX, overflowY, display } = getComputedStyle(box);
          if (display !== "inline" && (overflowX !== "visible" || overflowY !== "visible")) {
            const edge = box.getBoundingClientRect();
            [top, bottom] = [Math.max(top, edge.top), Math.min(bottom, edge.bottom)];
            [left, right] = [Math.max(left, edge.left), Math.min(right, edge.right)];
          }
          if (box === cell) break;
        }
        if (right - left < 1 || bottom - top < 3) continue;
        all = all ? { top: Math.min(all.top, top), bottom: Math.max(all.bottom, bottom),
          left: Math.min(all.left, left), right: Math.max(all.right, right) } : { top, bottom, left, right };
      }
      return all && { cell, ...all };
    };
    for (const row of elements) {
      const table = row.matches("tr, [role=row], li, dl > div");
      if (!table && !/flex|grid/.test(getComputedStyle(row).display)) continue;
      const cells = [...row.children].filter((cell) => counts(cell)
        && !/absolute|fixed|sticky/.test(getComputedStyle(cell).position))
        .map(shows).filter((cell) => cell !== null);
      for (let index = 1; index < cells.length; index++) {
        const [one, next] = [cells[index - 1], cells[index]];
        if (next.top >= one.bottom - 2 || one.top >= next.bottom - 2 || next.right < one.left) continue;
        const gap = next.left - one.right;
        if (gap < (table ? 5 : -1)) say("touching", one.cell, `and "${words(next.cell)}" ${Math.round(gap)}`);
      }
    }

    const CONTROLS = "[data-slot=button], [data-slot=segmented] > *, [role=tab], [role=radio], nav a, [data-slot=chip]";
    for (const control of elements.filter((element) => element.matches(CONTROLS))) {
      const walker = document.createTreeWalker(control, NodeFilter.SHOW_TEXT);
      while (walker.nextNode()) {
        const node = walker.currentNode;
        if (!node.textContent?.trim() || !counts(node.parentElement!)) continue;
        range.selectNodeContents(node);
        if (new Set([...range.getClientRects()].map((line) => Math.round(line.top))).size > 1) {
          say("two lines", control);
          break;
        }
      }
    }

    if (matchMedia("(pointer: coarse)").matches) {
      const TAPS = "button, input:not([type=hidden]), select, textarea, a[href], [role=switch], [role=tab], [role=radio]";
      for (const target of elements.filter((element) => element.matches(TAPS))) {
        // A row of a list is itself the thing to tap, also where its links let a tap through; a link
        // within a sentence is as high as its line.
        const look = getComputedStyle(target);
        if (target.matches(":disabled, [aria-disabled=true], [data-row-link]")
          || look.display === "inline" || look.pointerEvents === "none") continue;
        const own = (target.closest("label") ?? target).getBoundingClientRect();
        const after = getComputedStyle(target, "::after");
        const more = after.content !== "none" && after.position === "absolute";
        const [w, h] = [Math.max(own.width, more ? parseFloat(after.width) || 0 : 0),
          Math.max(own.height, more ? parseFloat(after.height) || 0 : 0)];
        if (w < 39.5 || h < 39.5) say("small", target, `${Math.round(w)}×${Math.round(h)}`);
      }
    }
    return [...found].sort();
  }, within);

/**
 * layoutProblems in each of the windows in turn, by window; those without a problem are left out,
 * so a page that holds together gives {}. The page stays open and is only resized. A page opened
 * for fingers goes through the windows of a phone and a tablet, any other through all the rest.
 */
export async function problemsByWindow(page: Page, within?: string, windows?: readonly Window[]) {
  const touch = await page.evaluate(() => matchMedia("(pointer: coarse)").matches);
  const own = WINDOWS.filter((window) => (touch ? window.touch || window.width <= 1100 : !window.touch));
  const found: Record<string, string[]> = {};
  for (const { width, height } of windows ?? own) {
    await page.setViewportSize({ width, height });
    // What was drawn for the window before may still be there.
    await page.waitForTimeout(50);
    const problems = await layoutProblems(page, within);
    if (problems.length) found[`${width}×${height}`] = problems;
  }
  return found;
}
