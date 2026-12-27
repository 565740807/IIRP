import assert from "node:assert/strict";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { buildSync } from "esbuild";

// The controls drawn to HTML: how a field, its note and its error are tied to the control in it.
const { outputFiles } = buildSync({
  stdin: {
    contents: `
      import { renderToStaticMarkup } from "react-dom/server.edge";
      import { Field } from "@/components/ui/field";
      import { Input, NumberInput, Textarea } from "@/components/ui/input";
      import { Select } from "@/components/ui/select";
      import { MemoryRouter } from "react-router-dom";
      import { Segmented, SegmentedLinks } from "@/components/ui/segmented";
      import { Checkbox, Switch } from "@/components/ui/switch";
      import { Chip } from "@/components/ui/chip";
      import { IconButton } from "@/components/ui/icon-button";
      import i18next from "i18next";
      import { initReactI18next } from "react-i18next";
      void i18next.use(initReactI18next).init({ lng: "en", resources: {} });
      const none = () => undefined;
      const options = [{ value: "a", label: "Alpha" }, { value: "b", label: "Beta" }];
      const controls = {
        input: <Input />, number: <NumberInput unit="%" value="1" accepts={none} onValue={none} />,
        textarea: <Textarea />, select: <Select options={options} value="b" />,
        switch: <Switch checked onChecked={none} />, checkbox: <Checkbox checked={false} onChecked={none} />,
      };
      const html = (node) => renderToStaticMarkup(node);
      export const names = Object.keys(controls);
      export const inField = (name, props) => html(<Field name="Period" {...props}>{controls[name]}</Field>);
      export const segmentedInField = html(
        <Field name="Side" note="Which trades"><Segmented options={options} value="b" onValue={none} /></Field>);
      export const range = html(<Field group name="Range" error="Too far">
        <Input aria-label="From" /><Input aria-label="To" /></Field>);
      export const changed = html(<Field name="Hold" changed was="Template: 20" data-field="hold"
        error={["Too long", "Not a whole number"]}><Input /></Field>);
      export const links = html(<MemoryRouter><SegmentedLinks label="Topics" value="b" options={[
        { value: "a", label: "Alpha", to: "?tab=a" }, { value: "b", label: "Beta", to: "?tab=b" }]} /></MemoryRouter>);
      export const counted = html(<IconButton label="Tasks" count={3}><i /></IconButton>);
      export const none0 = html(<IconButton label="Tasks" count={0}><i /></IconButton>);
      export const chip = html(<Chip label="Stocks" value="All" menu />);
      export const pressedChip = html(<Chip label="Mine" pressed={false} />);
      export const icon = html(<IconButton label="Filters"><i /></IconButton>);
      export const iconLink = html(<IconButton asChild label="Settings"><a href="/data"><i /></a></IconButton>);
    `,
    resolveDir: fileURLToPath(new URL("../src", import.meta.url)), loader: "tsx",
  },
  bundle: true, write: false, platform: "browser", format: "esm", jsx: "automatic",
  define: { "process.env.NODE_ENV": '"production"' }, logLevel: "error",
  tsconfig: fileURLToPath(new URL("../tsconfig.json", import.meta.url)),
});
const page = await import(`data:text/javascript;base64,${Buffer.from(outputFiles[0].text).toString("base64")}`);

const attribute = (tag, name) => new RegExp(` ${name}="([^"]*)"`).exec(tag)?.[1];
const label = (html) => /<label[^>]*>/.exec(html)[0];
const control = (html) => /<(?:input|select|textarea|button)[^>]*data-slot="(?!field)[^>]*>/.exec(html)[0];
const textOf = (html, id) => new RegExp(`id="${id}"[^>]*>(?:<span class="block">)?(?:<svg.*?</svg>)?([^<]*)`).exec(html)?.[1];

test("a field names and describes the control in it, whichever it is", () => {
  for (const name of page.names) {
    const plain = page.inField(name, {});
    assert.equal(attribute(label(plain), "for"), attribute(control(plain), "id"), name);
    assert.equal(attribute(control(plain), "aria-describedby"), undefined, name);
    assert.equal(attribute(control(plain), "aria-invalid"), undefined, name);

    const wrong = page.inField(name, { note: "Trading days", error: "Too long" });
    const described = attribute(control(wrong), "aria-describedby").split(" ");
    assert.deepEqual(described.map((id) => textOf(wrong, id)), ["Trading days", "Too long"], name);
    assert.equal(attribute(control(wrong), "aria-invalid"), "true", name);
  }
});

test("the way back to the default says what it resets, and shows only when there is one", () => {
  assert.doesNotMatch(page.inField("input", {}), /<button/);
  const html = page.inField("input", { onReset: () => undefined });
  const [own, field] = attribute(/<button[^>]*>/.exec(html)[0], "aria-labelledby").split(" ");
  assert.equal(attribute(/<button[^>]*>/.exec(html)[0], "id"), own);
  assert.equal(textOf(html, field), "Period");
});

test("a field names a group of buttons and a range of two boxes, each with a name of its own", () => {
  const group = /<div[^>]*role="radiogroup"[^>]*>/.exec(page.segmentedInField)[0];
  assert.equal(textOf(page.segmentedInField, attribute(group, "aria-labelledby")), "Side");
  assert.equal(textOf(page.segmentedInField, attribute(group, "aria-describedby")), "Which trades");
  assert.deepEqual([...page.segmentedInField.matchAll(/role="radio" aria-checked="(\w+)"/g)].map(([, on]) => on),
    ["false", "true"]);

  const range = /<div[^>]*role="group"[^>]*>/.exec(page.range)[0];
  assert.equal(textOf(page.range, attribute(range, "aria-labelledby")), "Range");
  assert.equal(textOf(page.range, attribute(range, "aria-describedby")), "Too far");
  assert.doesNotMatch(page.range, /<label/);
  assert.deepEqual([...page.range.matchAll(/<input[^>]*>/g)].map(([tag]) => attribute(tag, "aria-label")), ["From", "To"]);
});

test("a changed field says the value it started from and every thing that is wrong", () => {
  assert.match(page.changed, /^<div data-field="hold" data-slot="field" data-invalid="true" data-changed="true"/);
  const [was, wrong] = attribute(control(page.changed), "aria-describedby").split(" ");
  assert.equal(textOf(page.changed, was), "Template: 20");
  assert.deepEqual(page.changed.slice(page.changed.indexOf(`id="${wrong}"`)).match(/<\/svg>[^<]+/g),
    ["</svg>Too long", "</svg>Not a whole number"]);
});

test("segments with an address are links, the current one marked", () => {
  assert.match(page.links, /^<nav aria-label="Topics"/);
  assert.deepEqual([...page.links.matchAll(/<a[^>]*>/g)].map(([tag]) => [attribute(tag, "href"), attribute(tag, "aria-current")]),
    [["/?tab=a", undefined], ["/?tab=b", "page"]]);
});

test("an icon's number is read after its name; none shows nothing", () => {
  assert.match(page.counted, /data-count="3"/);
  assert.match(page.counted, /aria-label="Tasks \(3\)"/);
  assert.match(page.none0, /aria-label="Tasks"/);
  assert.doesNotMatch(page.none0, /data-count=/);
});

test("a chip is on or off only when told; an icon always has a name, as a button or a link", () => {
  assert.doesNotMatch(page.chip, /aria-pressed=/);
  assert.match(page.pressedChip, /aria-pressed="false"/);
  assert.match(page.icon, /^<button[^>]*type="button"[^>]*aria-label="Filters"/);
  assert.match(page.iconLink, /^<a[^>]*aria-label="Settings"/);
  assert.doesNotMatch(page.iconLink, /<button|type=/);
});
