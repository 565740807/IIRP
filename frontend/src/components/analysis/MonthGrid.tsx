/** Cell tint in the up or down color; stronger with size, full at ±10%. */
export function tint(value: string | null | undefined) {
  if (value == null) return undefined;
  const n = Number(value);
  const strength = Math.min(Math.abs(n) / 0.1, 1);
  const color = n >= 0 ? "var(--up)" : "var(--down)";
  return { backgroundColor: `color-mix(in oklab, ${color} ${Math.round(6 + strength * 38)}%, transparent)` };
}
