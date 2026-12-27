import { clsx, type ClassValue } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";

/**
 * The names index.css adds to Tailwind's theme. Without them `text-table text-up` would count as
 * two colors and lose the size (tests/classNames.test.mjs compares this list with index.css).
 */
export const THEME_NAMES = {
  text: ["price", "display", "answer", "figure", "heading", "block", "body", "entry", "table", "caption"],
  spacing: ["control", "control-x", "row", "row-list", "block-x", "block-y", "blocks", "topbar", "rail"],
  radius: ["control", "block"],
  ease: ["settle"],
  duration: ["press", "pop", "page", "panel", "arrive"],
};

const { duration, ...theme } = THEME_NAMES;
const merge = extendTailwindMerge({
  extend: { theme, classGroups: { duration: [{ duration }] } },
});

export function cn(...inputs: ClassValue[]) {
  return merge(clsx(inputs));
}
