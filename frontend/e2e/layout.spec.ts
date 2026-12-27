import { test, expect } from "@playwright/test";
import { layoutProblems, problemsByWindow } from "./layout";

// What layoutProblems finds, on small pages made for it; no page of the application is opened.
const page = (body: string) => `<!doctype html><meta name="viewport" content="width=device-width">
  <style>body{margin:0;font:14px/20px sans-serif} button,a{padding:0;border:0;font:inherit}</style>${body}`;

const BAD: [string, string, RegExp][] = [
  ["a page wider than the window", `<p style="width:3000px">wide</p>`, /^sideways "wide" 3000 in /],
  ["a word longer than its column", `<div data-card="days" style="width:40px"><b>Wednesday-afternoon</b></div>`,
    /^cut "Wednesday-afternoon" by \d+ in days$/],
  ["a line behind an edge", `<p style="height:28px;overflow:hidden;width:60px">two lines of words</p>`, /^cut .* in height$/],
  ["cells side by side without a gap", `<table><tr><td>Company<td>Amount</tr></table><style>td{padding:0 1px}table{border-spacing:0}</style>`,
    /^touching "Company" and "Amount" 2$/],
  ["texts over each other", `<div style="display:flex"><span style="width:20px;white-space:nowrap">Semiconductors</span><span>+1%</span></div>`,
    /^touching "Semiconductors" and "\+1%" -\d+$/],
  ["a button of two lines", `<button data-slot="button" style="width:60px">Change conditions</button>`, /^two lines "Change conditions"$/],
];
for (const [name, body, found] of BAD) {
  test(`finds ${name}`, async ({ page: tab }) => {
    await tab.setContent(page(body));
    expect((await layoutProblems(tab)).filter((problem) => found.test(problem))).toHaveLength(1);
  });
}

test("leaves alone what is right", async ({ page: tab }) => {
  await tab.setContent(page(`
    <p style="width:60px;overflow:hidden;white-space:nowrap;text-overflow:ellipsis">shortened with dots</p>
    <p style="height:20px;overflow:hidden">seen<br>wholly hidden</p>
    <div style="width:100px;overflow:auto"><p style="width:900px;white-space:nowrap">${"scrolls ".repeat(12)}</p></div>
    <div style="display:flex;gap:4px"><b>12</b><span>rows</span></div>
    <table><tr><td>Company<td>Amount</tr></table><style>td{padding:0 4px}</style>
    <div role="row"><button style="width:60px">a row's own name may wrap</button></div>
    <p data-layout-ok="shown on purpose" style="width:20px">Wednesday-afternoon</p>
    <p style="display:none;width:20px">Wednesday-afternoon</p>`));
  expect(await layoutProblems(tab)).toEqual([]);
});

test("measures what is tapped only in a window for fingers", async ({ page: tab, browser }) => {
  const body = page(`<button style="width:30px;height:30px">ok</button> <p>a <a href="#x">link in a line</a></p>
    <label style="display:block;height:44px;width:80px"><input type="checkbox"></label>
    <div role="row"><a data-row-link href="#y" style="display:block">row</a></div>`);
  await tab.setContent(body);
  expect(await layoutProblems(tab)).toEqual([]);
  const context = await browser.newContext({ viewport: { width: 820, height: 1180 }, hasTouch: true, isMobile: true });
  const touch = await context.newPage();
  await touch.setContent(body);
  expect(await layoutProblems(touch)).toEqual(['small "ok" 30×30']);
  await context.close();
});

test("goes through the windows and names those where something does not fit", async ({ page: tab }) => {
  await tab.setContent(page(`<p style="min-width:600px">needs six hundred</p>`));
  const found = await problemsByWindow(tab);
  expect(Object.keys(found)).toEqual(["375×800", "590×820"]);
});
