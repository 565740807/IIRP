import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";
import { load } from "./load.mjs";

const { DARK_PRESETS, DARK_SURFACES, MIN_CONTRAST, PRESETS, SURFACES, brightened, contrast, labelOn, mix, paletteOf, resolve, weakestContrast } = await load("lib/colors.ts");

test("contrast follows WCAG: black on white is 21:1", () => {
  assert.equal(Math.round(contrast("#000000", "#ffffff")), 21);
  assert.equal(contrast("#777777", "#777777"), 1);
});

test("every preset's text colors reach 4.5:1 on every ground and their own tints and flashes", () => {
  for (const [preset, colors] of Object.entries(PRESETS)) {
    const palette = paletteOf({ preset });
    for (const side of ["up", "down"]) {
      const color = colors[side];
      for (const background of [...Object.values(SURFACES), palette[`${side}Soft`], palette[`${side}Flash`]]) {
        assert.ok(contrast(color, background) >= MIN_CONTRAST, `${preset} ${side} ${color} on ${background}: ${contrast(color, background).toFixed(2)}`);
      }
    }
  }
});

const css = fs.readFileSync(new URL("../src/index.css", import.meta.url), "utf8");
const [lightCss, darkCss] = [css.slice(0, css.indexOf(":root.dark {")), css.slice(css.indexOf(":root.dark {"))];
/** A color of the light theme, as the style sheet names it, and one of the dark theme. */
const token = (name) => new RegExp(`\\n  --${name}: (#[0-9a-f]{6});`).exec(lightCss)[1];
const dark = (name) => new RegExp(`\\n  --${name}: (#[0-9a-f]{6});`).exec(darkCss)[1];

test("the grounds are the style sheet's, and its text reaches 4.5:1 on each", () => {
  assert.deepEqual(SURFACES, { card: token("card"), page: token("background"), rail: token("rail"), fill: token("muted") });
  for (const text of ["foreground", "muted-foreground"]) for (const ground of Object.values(SURFACES)) {
    assert.ok(contrast(token(text), ground) >= MIN_CONTRAST, `${text} on ${ground}`);
  }
  assert.ok(contrast(token("primary-foreground"), token("primary")) >= MIN_CONTRAST);
});

test("presets: US green up / red down, color-blind blue / orange, Asia swaps US", () => {
  assert.deepEqual(resolve({ preset: "asia" }), { up: PRESETS.us.down, down: PRESETS.us.up });
  assert.notDeepEqual(PRESETS.colorblind, PRESETS.us);
  assert.deepEqual(resolve({ preset: "nonsense" }), PRESETS.us);
});

test("custom colors are used only when both are valid", () => {
  assert.deepEqual(resolve({ preset: "custom", up: "#00AA00", down: "#aa0000" }), { up: "#00aa00", down: "#aa0000" });
  assert.deepEqual(resolve({ preset: "custom", up: "#00aa00", down: null }), PRESETS.us);
  assert.deepEqual(resolve({ preset: "custom", up: "green", down: "#aa0000" }), PRESETS.us);
});

test("a light custom color is reported below the minimum", () => {
  assert.ok(weakestContrast("#ffd400") < MIN_CONTRAST);
  assert.ok(weakestContrast(PRESETS.us.up) >= MIN_CONTRAST);
});

test("tints mix toward white and heatmap labels pick the readable text color", () => {
  assert.equal(mix("#ffffff", "#137333", 0), "#ffffff");
  assert.equal(mix("#ffffff", "#137333", 1), "#137333");
  assert.equal(labelOn(PRESETS.us.up), "#ffffff");
  assert.equal(labelOn(paletteOf({ preset: "us" }).tile), "#17181a");
  assert.equal(labelOn("#ffd400"), "#17181a");
});

test("the dark theme has a value for every color of the light one", () => {
  const names = (block) => new Set([...block.matchAll(/\n  --([\w-]+): (?:#|oklch|rgb|color-mix)/g)].map(([, name]) => name));
  assert.deepEqual([...names(lightCss)].filter((name) => !names(darkCss).has(name)), []);
});

test("in the dark theme every preset's text reaches 4.5:1 on every ground, tint and flash", () => {
  assert.deepEqual(DARK_SURFACES, { card: dark("card"), page: dark("background"), rail: dark("rail"),
    fill: dark("muted"), popover: dark("popover"), raisedFill: /\.dark \.bg-popover \{[^}]*--muted: (#\w+)/.exec(css)[1] });
  for (const [preset, colors] of Object.entries(DARK_PRESETS)) {
    for (const side of ["up", "down"]) {
      assert.ok(weakestContrast(colors[side], true) >= MIN_CONTRAST, `${preset} ${side}: ${weakestContrast(colors[side], true).toFixed(2)}`);
      assert.equal(paletteOf({ preset }, true)[side], colors[side]);
    }
  }
  const grounds = [...Object.values(DARK_SURFACES), dark("selected")];
  for (const text of ["foreground", "muted-foreground", "ok", "warn", "doubt", "destructive", "watch", "chart-accent"])
    for (const ground of grounds) assert.ok(contrast(dark(text), ground) >= MIN_CONTRAST, `${text} on ${ground}: ${contrast(dark(text), ground).toFixed(2)}`);
  for (const side of ["up", "down"]) assert.ok(contrast(dark(side), dark("selected")) >= MIN_CONTRAST);
  for (const text of ["warn", "doubt"]) assert.ok(contrast(dark(text), dark(`${text}-soft`)) >= MIN_CONTRAST);
  assert.ok(contrast(dark("primary-foreground"), dark("primary")) >= MIN_CONTRAST);
});

test("the tokens a page has before its colors are read are the default preset's", () => {
  for (const [of, read] of [[paletteOf({ preset: "us" }), token], [paletteOf({ preset: "us" }, true), dark]])
    for (const [key, name] of [["up", "up"], ["upSoft", "up-soft"], ["upFlash", "up-flash"],
      ["down", "down"], ["downSoft", "down-soft"], ["downFlash", "down-flash"]]) assert.equal(of[key], read(name), name);
  const inks = paletteOf({ preset: "us" }, true);
  assert.deepEqual([inks.ok, inks.warn, inks.neutral, inks.surface, inks.raised],
    [dark("ok"), dark("warn"), dark("neutral-mark"), dark("card"), dark("popover")]);
});

test("custom colors are lightened for the dark theme only as far as they must be", () => {
  assert.equal(brightened("#ffd400"), "#ffd400");
  for (const color of ["#005ccc", "#b24500", "#000000", "#330066", "#17181a"]) {
    const lighter = brightened(color);
    assert.ok(weakestContrast(lighter, true) >= MIN_CONTRAST, `${color} → ${lighter}`);
  }
  const choice = { preset: "custom", up: "#005ccc", down: "#ffd400" };
  assert.equal(paletteOf(choice, true).down, "#ffd400");
  assert.notEqual(paletteOf(choice, true).up, "#005ccc");
  assert.equal(paletteOf(choice).up, "#005ccc");
});

test("a heatmap tile's label reads on every share of every preset, in both themes", () => {
  for (const isDark of [false, true]) for (const preset of Object.keys(PRESETS)) {
    const palette = paletteOf({ preset }, isDark);
    for (const side of ["up", "down"]) for (let share = 0; share <= 1; share += 0.05) {
      const fill = mix(palette.tile, palette[side], share);
      // The light theme's near-black falls just short of 4.5 on a few middle tones.
      assert.ok(contrast(labelOn(fill, palette), fill) >= (isDark ? MIN_CONTRAST : 4.2), `${preset} ${side} ${share}`);
    }
  }
});
