/// <reference types="vite/client" />
import { StrictMode, type ComponentType } from "react";
import ReactDOM from "react-dom/client";
import { LazyMotion, MotionConfig, domAnimation } from "motion/react";
import { MemoryRouter } from "react-router-dom";
import { TapTitles } from "@/components/ui/tap-title";
import { TooltipProvider } from "@/components/ui/tooltip";
import i18n, { initialize } from "../i18n";
import { cn } from "../lib/utils";
import { initColors, setColorChoice, type Preset } from "../lib/colors";
import { setTheme, type Theme } from "../lib/theme";
import { useText } from "./Case";
import { Stage, type PageProps } from "./Stage";
import "../index.css";

/**
 * Every shared component in all its variants, for development only: `npm run dev`, then
 * /catalog.html. Each file in examples/ is one section, found by itself; its words are in
 * locales/<the same name>.json. The address holds the choices, so a view can be linked or
 * photographed: ?lang=zh&colors=colorblind&theme=dark&input=touch&only=Segmented,Select
 *
 * Each file in pages/ is a whole page built with one of the skeletons (components/layout), its
 * words in locales/Pages.json: ?page=Entity shows it as the application would, over the whole
 * window; &without=below,second leaves parts out.
 */
const examples = import.meta.glob<{ default: ComponentType }>("./examples/*.tsx", { eager: true });
const SECTIONS = Object.entries(examples)
  .map(([path, module]) => ({ name: /([^/]+)\.tsx$/.exec(path)![1], Example: module.default }))
  .sort((a, b) => a.name.localeCompare(b.name));

const pages = import.meta.glob<{ default: ComponentType<PageProps> }>("./pages/*.tsx", { eager: true });
const PAGES = Object.entries(pages)
  .map(([path, module]) => ({ name: /([^/]+)\.tsx$/.exec(path)![1], Page: module.default }));

const CHOICES = {
  lang: ["en", "zh"],
  colors: ["us", "colorblind", "asia"],
  theme: ["light", "dark"],
  input: ["auto", "mouse", "touch"],
} as const;
type Choice = keyof typeof CHOICES;

const address = new URLSearchParams(window.location.search);
const chosen = (choice: Choice) => {
  const asked = address.get(choice);
  return CHOICES[choice].find((value) => value === asked) ?? CHOICES[choice][0];
};
const page = PAGES.find(({ name }) => name === address.get("page"));
const without = new Set(address.get("without")?.split(",") ?? []);
const only = address.get("only")?.split(",").filter(Boolean) ?? [];

function linkTo(name: string, value: string) {
  const next = new URLSearchParams(address);
  next.set(name, value);
  return `?${next}`;
}

function Catalog() {
  const say = useText("catalog");
  const shown = SECTIONS.filter(({ name }) => !only.length || only.includes(name));
  return (
    <main className="mx-auto max-w-[1800px] space-y-8 p-4">
      <header className="space-y-2">
        <h1 className="text-heading font-semibold">{say("title")}</h1>
        <nav className="flex flex-wrap gap-x-6 gap-y-1 text-body">
          {(Object.keys(CHOICES) as Choice[]).map((choice) => (
            <span key={choice} className="flex flex-wrap items-center gap-x-3">
              <span className="text-muted-foreground">{say(choice)}</span>
              {CHOICES[choice].map((value) => (
                <a key={value} href={linkTo(choice, value)}
                  aria-current={value === chosen(choice) || undefined}
                  className={cn("underline-offset-4 hover:underline",
                    value === chosen(choice) && "font-semibold underline")}>
                  {say(`${choice}.${value}`)}
                </a>
              ))}
            </span>
          ))}
        </nav>
        <nav className="flex flex-wrap gap-x-3 gap-y-1 text-caption">
          <a href={linkTo("only", "")} className="hover:underline">{say("all")}</a>
          {SECTIONS.map(({ name }) => (
            <a key={name} href={linkTo("only", name)} className="hover:underline">{name}</a>
          ))}
          {PAGES.map(({ name }) => (
            <a key={name} href={linkTo("page", name)} className="font-semibold hover:underline">{name}</a>
          ))}
        </nav>
      </header>
      {shown.map(({ name, Example }) => (
        <section key={name} data-example={name} aria-labelledby={`example-${name}`} className="space-y-3">
          <h2 id={`example-${name}`} className="border-b pb-1 text-block font-semibold">{name}</h2>
          <div className="grid gap-blocks md:grid-cols-2 xl:grid-cols-3"><Example /></div>
        </section>
      ))}
    </main>
  );
}

if (chosen("input") !== "auto") document.documentElement.dataset.input = chosen("input");
setTheme(chosen("theme") as Theme);
initColors();
setColorChoice({ preset: chosen("colors") as Preset });
await initialize();
await i18n.changeLanguage(chosen("lang"));
await document.fonts.load('1em "Inter Variable"').catch(() => undefined);
ReactDOM.createRoot(document.getElementById("catalog")!).render(
  <StrictMode>
    <MotionConfig reducedMotion="user">
      <LazyMotion features={domAnimation}>
        <TooltipProvider>
          <MemoryRouter>
            {page ? <Stage><page.Page has={(part) => !without.has(part)} /></Stage> : <Catalog />}
            <TapTitles />
          </MemoryRouter>
        </TooltipProvider>
      </LazyMotion>
    </MotionConfig>
  </StrictMode>,
);
