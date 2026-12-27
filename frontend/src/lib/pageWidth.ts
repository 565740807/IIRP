import { createContext, useContext, useLayoutEffect, useState, type RefObject } from "react";

/** The arrangements of a page from its narrowest, as index.css names them (page-mid …). */
const SIZES = ["narrow", "mid", "wide", "roomy", "huge"] as const;
export type PageSize = (typeof SIZES)[number];

/** The skeleton around a component (components/layout/frame.tsx). */
export const PageFrame = createContext<HTMLElement | null>(null);

/** Calls back now and whenever the element's size changes. */
function onSize(element: Element, changed: () => void) {
  changed();
  const observer = new ResizeObserver(changed);
  observer.observe(element);
  return () => observer.disconnect();
}

/**
 * Whether the page around this component has at least the room of `size`: read from the skeleton's
 * own styles, so it never differs from what is on the screen. For what styles cannot do, such as
 * not reading what is not shown. False outside a skeleton, and so in the component that draws it.
 */
export function usePageWide(size: Exclude<PageSize, "narrow" | "mid"> = "wide") {
  const frame = useContext(PageFrame);
  const [wide, setWide] = useState(false);
  useLayoutEffect(() => {
    if (!frame) return;
    return onSize(frame, () => {
      const now = getComputedStyle(frame).getPropertyValue("--page").trim() as PageSize;
      setWide(SIZES.indexOf(now) >= SIZES.indexOf(size));
    });
  }, [frame, size]);
  return wide;
}

/**
 * Whether an element is at least so many pixels wide; it draws again only when that changes. With
 * `text` the pixels are meant for that font size, and the element's own larger one needs more.
 */
export function useReaches(ref: RefObject<HTMLElement | null>, width: number, text?: number) {
  const [reaches, setReaches] = useState(false);
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) return;
    return onSize(element, () => {
      const scale = text ? parseFloat(getComputedStyle(element).fontSize) / text : 1;
      setReaches(element.offsetWidth >= Math.floor(width * scale));
    });
  }, [ref, width, text]);
  return reaches;
}
