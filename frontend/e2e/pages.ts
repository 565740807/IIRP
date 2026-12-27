import fs from "node:fs";
import { sample } from "./fixtures";

/**
 * The addresses in pages.json here and beside each optional feature's tests ("{name}" stands for a
 * value of the fixtures): ``pages`` each on its own, ``switches`` a page and another about something
 * else (a company, a person, a range), which must show nothing of the first.
 */
type Listed = { pages: string[]; switches: [string, string][] };
const features = new URL("../src/features/", import.meta.url);
const lists: Listed[] = [new URL("pages.json", import.meta.url), ...(fs.existsSync(features)
  ? fs.readdirSync(features) : []).map((name) => new URL(`${name}/e2e/pages.json`, features))]
  .filter((file) => fs.existsSync(file)).map((file) => JSON.parse(fs.readFileSync(file, "utf8")));

export const pages = lists.flatMap((list) => list.pages);
export const switches = lists.flatMap((list) => list.switches);
export const address = (link: string) => link.replace(/\{(\w+)\}/g, (_, name) => sample[name]);
