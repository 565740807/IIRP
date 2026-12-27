import assert from "node:assert/strict";
import { test } from "node:test";
import * as echarts from "echarts";
import { load } from "./load.mjs";

const { candleStyle, provisionalStyle } = await load("lib/candles");

test("rises stay hollow and falls filled even when both colors are identical", () => {
  const chart = echarts.init(null, null, { renderer: "svg", ssr: true, width: 400, height: 240 });
  try {
    chart.setOption({ animation: false, xAxis: { type: "category", data: ["rise", "fall"] },
      yAxis: { show: false }, series: [{ type: "candlestick",
        data: [[10, 20, 8, 22], { value: [20, 10, 8, 22], itemStyle: provisionalStyle }],
        itemStyle: candleStyle({ up: "#555555", down: "#555555", surface: "#f7f7f8" }) }] });
    const svg = chart.renderToSVGString();
    assert.match(svg, /fill="#f7f7f8"[^>]*stroke="#555555"/);
    assert.match(svg, /fill="#555555"[^>]*stroke="#555555"[^>]*stroke-dasharray=/);
  } finally { chart.dispose(); }
});
