import { useEffect, useMemo, useState, type ReactNode } from "react";
import { EntityContribution, type ChartLayer, type EntityIdentity, type LayerPoint } from "@/lib/entityExtensions";

// Where a test stores the points, in the page's session storage.
const KEY = "iirp.e2e.points";
// The event that adds a level: its detail is the price.
const LEVEL = "iirp.e2e.level";

function stored(): LayerPoint[] {
  try {
    return JSON.parse(sessionStorage.getItem(KEY) ?? "[]");
  } catch {
    return [];
  }
}

/**
 * A chart layer of dated points for the browser suite, built only into its own run: on
 * a company page it draws the points a test stored under ``iirp.e2e.points``, and a
 * click on a mark writes the day and its points' keys to the page's ``data-e2e-point``.
 * An ``iirp.e2e.level`` event on the window draws a line at its price over the open chart, as a
 * module does whose answer comes after the prices.
 */
export function entityExtension({ entity, children }: { entity: EntityIdentity; children: ReactNode }) {
  const [level, setLevel] = useState<number | null>(null);
  useEffect(() => {
    const add = (event: Event) => setLevel((event as CustomEvent<number>).detail);
    window.addEventListener(LEVEL, add);
    return () => window.removeEventListener(LEVEL, add);
  }, []);
  const value = useMemo(() => {
    const points = entity.kind === "company" ? stored() : [];
    const chartLayers: ChartLayer[] = [];
    if (points.length) chartLayers.push({
      id: "e2e-points", points,
      onPoint: (date: string, own: readonly LayerPoint[]) => {
        document.body.dataset.e2ePoint = JSON.stringify({ date, keys: own.map((point) => point.key) });
      },
    });
    if (level !== null) chartLayers.push({ id: "e2e-level", levels: [{ price: level }] });
    return chartLayers.length ? { chartLayers } : {};
  }, [entity.kind, level]);
  return <EntityContribution value={value}>{children}</EntityContribution>;
}
