import type { Palette } from "./colors";

/** Hollow rises and filled falls remain distinct when the palette cannot be distinguished. */
export function candleStyle(palette: Pick<Palette, "up" | "down" | "surface">) {
  return {
    color: palette.surface, color0: palette.down,
    borderColor: palette.up, borderColor0: palette.down,
  };
}

/** An unfinished session keeps its direction's body and adds a dashed outline. */
export const provisionalStyle = { borderType: "dashed" as const, borderWidth: 1.5 };
