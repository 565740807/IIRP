import { useEffect, useState } from "react";

const PREFIX = "iirp.kept-height";
// Window widths within the same 100 px share a kept height: a block's lines wrap alike there.
const STEP = 100;
// A height read back outside these bounds is not trusted (an earlier page's error, a tiny window).
const LEAST = 24;
const MOST = 1200;

const storageKey = (name: string) =>
  `${PREFIX}.${name}.${Math.round(window.innerWidth / STEP) * STEP}`;

function read(name: string) {
  try {
    const value = Number(window.localStorage.getItem(storageKey(name)));
    return value >= LEAST && value <= MOST ? value : null;
  } catch {
    return null;
  }
}

/**
 * The height a block had when it was last drawn with its content at about this window width,
 * so its outline keeps that room while it is read and the blocks under it do not move when it
 * comes (null the first time). The returned ref goes on the block drawn with its content (not on
 * the outline), whose height is kept each time it changes.
 */
export function useKeptHeight<T extends HTMLElement>(name: string) {
  const [element, ref] = useState<T | null>(null);
  const [kept] = useState(() => (typeof window === "undefined" ? null : read(name)));
  useEffect(() => {
    if (!element) return;
    const keep = () => {
      try {
        window.localStorage.setItem(storageKey(name),
          String(Math.round(element.getBoundingClientRect().height)));
      } catch {
        // Without storage the outline keeps its own height.
      }
    };
    const observer = new ResizeObserver(keep);
    observer.observe(element);
    return () => observer.disconnect();
  }, [name, element]);
  return [ref, kept] as const;
}
