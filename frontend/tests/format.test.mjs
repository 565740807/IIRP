import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { buildSync } from "esbuild";
import { fileURLToPath } from "node:url";

// One bundle, so the formatters read the same i18n instance the test switches.
const { outputFiles } = buildSync({
  stdin: {
    contents: 'export { setLanguage, initialize } from "./i18n"; export { formatCompact, formatMoney, formatSignedRatio, formatPrice, formatNumber, formatDay, formatEt, formatAccepted, formatSigned, formatSignedPercent } from "./lib/format";',
    resolveDir: fileURLToPath(new URL("../src", import.meta.url)),
    loader: "ts",
  },
  bundle: true, write: false, platform: "node", format: "esm",
  tsconfig: fileURLToPath(new URL("../tsconfig.json", import.meta.url)),
  loader: { ".json": "json" },
});
const { setLanguage, initialize, formatCompact, formatMoney, formatSignedRatio, formatPrice, formatNumber, formatDay, formatEt, formatAccepted, formatSigned, formatSignedPercent } =
  await import(`data:text/javascript;base64,${Buffer.from(outputFiles[0].text).toString("base64")}`);

await initialize();

const amounts = [
  [1_000, "$1,000", "$1,000"],
  [10_000, "$1.00万", "$10.0K"],
  [19_000, "$1.90万", "$19.0K"],
  [19_890, "$1.99万", "$19.9K"],
  [99_999, "$10.0万", "$100K"],
  [100_000, "$10.0万", "$100K"],
  [193_690, "$19.4万", "$194K"],
  [603_710, "$60.4万", "$604K"],
  [1_000_000, "$100万", "$1.00M"],
  [1_480_000, "$148万", "$1.48M"],
  [10_000_000, "$1,000万", "$10.0M"],
  [29_412_345, "$2,941万", "$29.4M"],
  [92_150_000, "$9,215万", "$92.2M"],
  [99_996_000, "$1.00亿", "$100M"],
  [100_000_000, "$1.00亿", "$100M"],
  [123_456_789, "$1.23亿", "$123M"],
  [1_000_000_000, "$10.0亿", "$1.00B"],
  [10_000_000_000, "$100亿", "$10.0B"],
];

for (const language of ["zh", "en"]) {
  test(`${language}: compact amounts retain three significant digits across 1e3–1e10`, async () => {
    await setLanguage(language);
    for (const [value, zh, en] of amounts) {
      const expected = language === "zh" ? zh : en;
      assert.equal(formatMoney(value), expected, String(value));
      assert.equal(formatMoney(value, { signed: true }), "+" + expected);
      assert.equal(formatMoney(-value), "−" + expected);
      assert.equal(formatMoney(String(value)), expected);
    }
    assert.equal(formatMoney(9_999), "$9,999");
    assert.equal(formatMoney(1_234.5), "$1,235");
    assert.equal(formatMoney(19_890, { currency: "EUR" }).startsWith("€"), true);
    assert.equal(formatMoney(19_890, { language: language === "en" ? "zh" : "en" }), language === "en" ? "$1.99万" : "$19.9K");
    // Counts keep their own precision; monetary rounding must not change shares.
    assert.equal(formatCompact(20_678_630), language === "zh" ? "2067.86万" : "20.68M");
  });

  test(`${language}: numbers use the minus sign and prices below one show four decimals`, async () => {
    await setLanguage(language);
    assert.equal(formatNumber(-1234.5), "−1,234.5");
    // Amounts read from a link follow the interface language, not the browser's.
    assert.equal(formatNumber("2500000.5"), "2,500,000.5");
    assert.ok(formatCompact(-20_678_630).startsWith("−"));
    for (const [value, expected] of [[0, "$0.00"], [0.1, "$0.1000"], [.0001, "$0.0001"], [.99994, "$0.9999"], [.99999, "$1.00"], [1, "$1.00"], [123.456, "$123.46"]]) {
      assert.equal(formatPrice(value), expected);
      if (value) assert.equal(formatPrice(-value), "−" + expected);
    }
    assert.equal(formatNumber(-0), "0");
    for (const value of [null, undefined, "", "bad", NaN, Infinity]) {
      for (const format of [formatMoney, formatCompact, formatPrice, formatNumber]) assert.equal(format(value), "—");
    }
  });

  test(`${language}: dates distinguish table cells from prose and follow the Eastern year`, async (context) => {
    await setLanguage(language);
    context.mock.timers.enable({ apis: ["Date"], now: new Date("2026-10-21T12:00:00Z") });
    const zh = language === "zh";
    assert.equal(formatDay("2026-10-20"), zh ? "10月20日" : "Oct 20");
    assert.equal(formatDay("2025-10-20"), zh ? "2025年10月20日" : "Oct 20, 2025");
    assert.equal(formatDay("2026-10-20", { numeric: true }), "10/20");
    assert.equal(formatDay("2025-10-20", { numeric: true }), zh ? "2025/10/20" : "10/20/2025");
    assert.equal(formatDay("2026-10-20", { year: true }), zh ? "2026年10月20日" : "Oct 20, 2026");
    assert.equal(formatDay("2025-10-20", { year: false }), zh ? "10月20日" : "Oct 20");
    assert.equal(formatEt("2026-10-21T17:11:00Z", { numeric: true }), zh ? "10/21 13:11 美东" : "10/21 13:11 ET");
    assert.equal(formatEt("2025-10-21T17:11:00Z", { numeric: true }), zh ? "2025/10/21 13:11 美东" : "10/21/2025 13:11 ET");
    assert.equal(formatEt("2026-10-21T17:11:00Z"), zh ? "10月21日 13:11 美东" : "Oct 21 1:11 PM ET");
    assert.equal(formatDay(null), "—");
    // A fact known only by its filing date shows that date, never the 22:00 bound as a time.
    assert.equal(formatAccepted("2026-10-22T02:00:00Z", "filing_date", { numeric: true }), "10/21");
    assert.equal(formatAccepted("2025-10-22T02:00:00Z", "filing_date"), zh ? "2025年10月21日" : "Oct 21, 2025");
    assert.equal(formatAccepted("2026-10-21T17:11:00Z", null, { numeric: true }), zh ? "10/21 13:11 美东" : "10/21 13:11 ET");
    assert.equal(formatAccepted(null, "filing_date"), "—");
    context.mock.timers.setTime(new Date("2027-01-01T00:30:00Z").getTime());
    assert.equal(formatDay("2026-10-20", { numeric: true }), "10/20");
    assert.equal(formatDay("2027-01-01", { numeric: true }), zh ? "2027/1/1" : "1/1/2027");
    assert.equal(formatEt("2027-01-01T00:30:00Z", { numeric: true }), zh ? "12/31 19:30 美东" : "12/31 19:30 ET");
    // Narrow columns of recent trades keep a month and a day across New Year; half a year away
    // the year is named again.
    context.mock.timers.setTime(new Date("2027-01-04T15:00:00Z").getTime());
    const recent = { numeric: true, recent: true };
    assert.equal(formatDay("2026-12-22", { numeric: true }), zh ? "2026/12/22" : "12/22/2026");
    assert.equal(formatDay("2026-12-22", recent), "12/22");
    assert.equal(formatDay("2026-06-30", recent), zh ? "2026/6/30" : "6/30/2026");
    assert.equal(formatDay("2026-01-05", recent), zh ? "2026/1/5" : "1/5/2026");
    assert.equal(formatEt("2026-12-22T14:57:00Z", recent), zh ? "12/22 09:57 美东" : "12/22 09:57 ET");
    assert.equal(formatEt("2026-01-05T14:57:00Z", recent), zh ? "2026/1/5 09:57 美东" : "1/5/2026 09:57 ET");
  });

  test(`${language}: rounding selects notation and removes negative zero`, async () => {
    await setLanguage(language);
    assert.equal(formatNumber(-0.001), "0");
    assert.equal(formatSigned(-0.001), "0.00");
    assert.equal(formatSignedPercent(-0.001), "0.00%");
    assert.equal(formatMoney(-0.004), "$0.00");
    assert.equal(formatMoney(-0.004, { signed: true }), "$0.00");
    assert.equal(formatPrice(-0.00001), "$0.00");
    assert.equal(formatMoney(99.995), "$100");
    assert.equal(formatMoney(9_999.5), language === "zh" ? "$1.00万" : "$10.0K");
    assert.equal(formatMoney(9_995_000), language === "zh" ? "$1,000万" : "$10.0M");
    assert.equal(formatMoney(25_690_000), language === "zh" ? "$2,569万" : "$25.7M");
    assert.equal(formatMoney(99_950_000), language === "zh" ? "$9,995万" : "$100M");
    assert.equal(formatPrice(.9999), "$0.9999");
    assert.equal(formatPrice(.99999), "$1.00");
  });

  test(`${language}: fractional amounts round once at the chosen precision`, async () => {
    await setLanguage(language);
    const cases = [
      [99.9949, "$99.99", "$99.99"], [99.995, "$100", "$100"],
      [9_999.49, "$9,999", "$9,999"], [9_999.50, "$1.00万", "$10.0K"],
      [10_049.49, "$1.00万", "$10.0K"], [10_049.50, "$1.00万", "$10.0K"],
      [10_050, "$1.01万", "$10.1K"],
      [21_349.49, "$2.13万", "$21.3K"], [21_349.50, "$2.13万", "$21.3K"],
      [21_350, "$2.14万", "$21.4K"],
      [9_994_999.49, "$999万", "$9.99M"], [9_994_999.50, "$999万", "$9.99M"],
      [9_995_000, "$1,000万", "$10.0M"],
      [25_694_999.49, "$2,569万", "$25.7M"], [25_694_999.50, "$2,569万", "$25.7M"],
      [25_695_000, "$2,570万", "$25.7M"],
      [99_994_999.49, "$9,999万", "$100M"], [99_994_999.50, "$9,999万", "$100M"],
      [99_995_000, "$1.00亿", "$100M"],
      [100_499_999.49, "$1.00亿", "$100M"], [100_499_999.50, "$1.00亿", "$100M"],
      [100_500_000, "$1.01亿", "$101M"],
    ];
    for (const [value, zh, en] of cases) {
      const fixed = language === "zh" ? zh : en;
      const prose = fixed.replace(/\.0+(?=[KMB万亿])/g, "");
      for (const trimZeros of [false, true]) for (const signed of [false, true]) for (const sign of [1, -1]) {
        const expected = (sign < 0 ? "−" : signed ? "+" : "") + (trimZeros ? prose : fixed);
        assert.equal(formatMoney(sign * value, { trimZeros, signed }), expected, JSON.stringify({ value, sign, trimZeros, signed }));
        assert.equal(formatMoney(String(sign * value), { trimZeros, signed }), expected);
      }
    }
  });

  test(`${language}: prose and legal ranges trim zeros while cells retain them`, async () => {
    await setLanguage(language);
    for (const [value, fixed, prose] of language === "zh"
      ? [[130_000, "$13.0万", "$13万"], [500_000, "$50.0万", "$50万"], [1_000_000, "$100万", "$100万"]]
      : [[40_000, "$40.0K", "$40K"], [15_000, "$15.0K", "$15K"], [1_000_000, "$1.00M", "$1M"]]) {
      assert.equal(formatMoney(value), fixed);
      assert.equal(formatMoney(value, { trimZeros: true }), prose);
    }
    assert.equal(formatMoney(1_001, { trimZeros: true }), "$1,001");
  });
}

test("ratios are signed percents; zero after rounding has no sign", async () => {
  await setLanguage("en");
  assert.equal(formatSignedRatio("0.021"), "+2.1%");
  assert.equal(formatSignedRatio("-0.0633"), "−6.3%");
  assert.equal(formatSignedRatio("0.0004"), "0.0%");
});


test("locale dictionaries no longer carry unused compact-unit labels", () => {
  for (const language of ["en", "zh"]) {
    const messages = JSON.parse(readFileSync(new URL(`../src/locales/${language}/translation.json`, import.meta.url)));
    assert.equal("ui.number.wan" in messages, false);
    assert.equal("ui.number.yi" in messages, false);
  }
});

test("event window captions leave the n value to the picker in both languages", () => {
  for (const language of ["en", "zh"]) {
    const messages = JSON.parse(readFileSync(new URL(
      `../src/locales/${language}/translation.json`, import.meta.url,
    )));
    const label = messages["ui.events.n_label"];
    assert.equal(label, language === "en" ? "Window" : "统计窗口");
    assert.match(messages["ui.window.n_button"], /\{\{n\}\}/);
  }
});
