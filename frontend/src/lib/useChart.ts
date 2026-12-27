import { useEffect, useImperativeHandle, useRef, type Ref } from "react";
import * as echarts from "echarts/core";
import { bindFinger } from "@/lib/chartRead";
import { PLAIN_THEME, surfaceOf } from "@/lib/chartTheme";
import { inLight } from "@/lib/theme";

/** What a page can ask of a chart it holds a ref to. */
export type ChartHandle = { save: () => void };

/** Ends every chart's running animation at its last frame. */
function settle() {
  for (const node of document.querySelectorAll<HTMLElement>("[_echarts_instance_]")) {
    const zr = echarts.getInstanceByDom(node)?.getZr();
    if (!zr) continue;
    for (const shape of zr.storage.getDisplayList(true)) shape.stopAnimation(undefined, true);
    zr.flush();
  }
}

/** Saves the chart as a PNG at twice its size, on the background it is drawn on; always the light
 * theme's, whatever the page shows. */
export function saveChart(chart: echarts.ECharts | null, element: Element | null, name: string) {
  if (!chart) return;
  const link = document.createElement("a");
  link.download = `${name}.png`;
  link.href = inLight(() => chart.getDataURL({ type: "png", pixelRatio: 2, excludeComponents: ["toolbox"],
    backgroundColor: surfaceOf(element, PLAIN_THEME.surface) }), settle);
  link.click();
}

/**
 * One ECharts instance for the element's life: it follows the element's size and a finger on it,
 * and stays when what it draws changes. ``onResize`` runs after a resize, for what depends on it.
 */
export function useChart(name: string, ref?: Ref<ChartHandle>, onResize?: () => void) {
  const element = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const resized = useRef(onResize);
  resized.current = onResize;
  useEffect(() => {
    const node = element.current;
    if (!node) return;
    const instance = echarts.init(node);
    chart.current = instance;
    const observer = new ResizeObserver(() => {
      // Hidden, it has no size; it keeps its layout for when it shows again.
      if (!node.clientWidth) return;
      instance.resize();
      resized.current?.();
    });
    observer.observe(node);
    const release = bindFinger(node, instance);
    return () => { release(); observer.disconnect(); instance.dispose(); chart.current = null; };
  }, []);
  useImperativeHandle(ref, () => ({ save: () => saveChart(chart.current, element.current, name) }),
    [name]);
  return { element, chart };
}
