/**
 * What check-ui.mjs finds and what it leaves alone. A line with `expect: <rule> [<rule>...]` breaks
 * those rules, once for each time a rule is named; every other line is right as it is. Never rendered.
 */
import { createElement, type ReactNode } from "react";

declare const m: { button: (props: object) => ReactNode; div: (props: object) => ReactNode };
declare const Input: (props: object) => ReactNode;
declare const Button: (props: object) => ReactNode;
declare function cn(...classes: unknown[]): string;
declare function rgba(value: string): string;

const BOX = "flex min-w-0 flex-col rounded-lg border bg-card";
const FIELD = "h-8 rounded-md border bg-card px-2";
const WIDE = "(min-width: 1800px)"; // expect: breakpoint
const STILL = "(prefers-reduced-motion: reduce)";
const LINE = "#7c3aed"; // expect: color
const SOFT = { before: "rgba(148, 163, 184, 0.18)", after: "#fff" }; // expect: color color
const NAMED = { up: "var(--up)", mixed: "color-mix(in oklch, var(--up) 12%, transparent)" };
const SHADOW = "0 2px 8px rgb(15 23 42 / 0.12)"; // expect: color
const made = (value: string) => rgba(value);

export function Controls({ save }: { save: () => void }) {
  return <>
    <button type="button" onClick={save}>x</button>{/* expect: button */}
    <m.button onClick={save} />{/* expect: button */}
    <input aria-label="x" />{/* expect: input */}
    <input type="hidden" name="x" />
    <select aria-label="x" className={FIELD} />{/* expect: select */}
    <textarea aria-label="x" />{/* expect: textarea */}
    <table><tbody><tr><td /></tr></tbody></table>{/* expect: table */}
    {createElement("button", { onClick: save })}{/* expect: button */}
    {createElement("div")}
    <Button onClick={save}>{"<button>"}</Button>
    <Input aria-label="button" className={FIELD} />
  </>;
}

export function area() {
  return document.createElement("textarea");
}

export function Sizes() {
  return <>
    <p className="text-[11px]" />{/* expect: size */}
    <p className="hover:text-[0.8rem]/4 [&_td]:!text-[13px]" />{/* expect: size size */}
    <p className="[font-size:11px]" />{/* expect: size */}
    <p style={{ fontSize: 11, width: 20 }} />{/* expect: size */}
    <p className="text-sm text-[length:var(--text-price)] text-[var(--muted-foreground)]" />
    <p className="h-[11px] w-[calc(100%-2rem)] leading-[1.2] tracking-[0.02em]" />
  </>;
}

export function Radii() {
  return <>
    <p className="rounded-[3px] rounded-t-[10px]" />{/* expect: radius radius */}
    <p style={{ borderRadius: "3px" }} />{/* expect: radius */}
    <p className="rounded-lg rounded-[inherit] rounded-[var(--radius-card)] rounded-(--radius-card)" />
  </>;
}

export function Colors({ on, tone }: { on: boolean; tone: string }) {
  return <>
    <p className={cn("p-2", on ? "text-red-600" : "hover:bg-indigo-50/40")} />{/* expect: color color */}
    <p className={`border-l-orange-200 ${on ? "text-white" : ""}`} />{/* expect: color color */}
    <p className="bg-[#f7f7f8] shadow-[0_1px_2px_rgb(0_0_0/0.04)]" />{/* expect: color color */}
    <p style={{ color: "#123456" }} />{/* expect: color */}
    <p style={{ background: tone, color: "var(--down)" }} />
    <p className="bg-up-soft text-up border-border bg-[color-mix(in_oklch,var(--up),transparent)]" />
    <p className="bg-transparent text-current shadow-[inset_0_-1px_0_var(--color-border)]" />
    <a href="#facade">#123</a>
    <svg><path fill="url(#fade)" /></svg>
  </>;
}

export function find(root: HTMLElement) {
  return root.querySelector("#add") ?? root.querySelector("#decade");
}

export function Times() {
  return <>
    <p className="duration-[220ms] delay-[80ms]" />{/* expect: time time */}
    <p className="animate-[slide_1.2s_linear]" />{/* expect: time */}
    <m.div transition={{ duration: 0.25, ease: "easeOut" }} />{/* expect: time */}
    <m.div animate={{ opacity: 1, transition: { duration: 0.2 } }} />{/* expect: time */}
    <m.div transition={{ duration: 0 }} exit={{ opacity: 0 }} />
    <p className="duration-200 duration-[var(--time-pop)] transition-[width] animate-[flow_var(--time)_linear]" />
  </>;
}

export function Cards({ open }: { open: boolean }) {
  return <>
    <section className="rounded-lg border bg-card p-3" />{/* expect: card */}
    <section className={cn("rounded-lg p-3", open && "border bg-card")} />{/* expect: card */}
    <section className={cn(BOX, "p-3")} />{/* expect: card */}
    <section className="panel p-3" />{/* expect: card */}
    <section className="rounded-lg border bg-popover shadow-md" />
    <section className="rounded-lg border-b bg-card" />
    <section className="rounded-lg border p-3 hover:bg-card" />
    <span className="size-4 rounded-sm border bg-card" />
    <label className="rounded-md border bg-card px-2" />
    <a href="/x" className="inline-flex rounded-md border bg-card px-2" />
    <thead className="sticky top-0 border-b bg-card" />
  </>;
}

export function Breakpoints() {
  return <>
    <p className="grid gap-2 md:grid-cols-2 xl:grid-cols-3" />{/* expect: breakpoint breakpoint */}
    <p className="min-[1400px]:flex max-lg:hidden" />{/* expect: breakpoint breakpoint */}
    <p className="@container/box @md:flex @[30rem]/box:grid @max-[900px]:hidden" />{/* expect: breakpoint breakpoint breakpoint */}
    <p className="[@media(min-height:860px)]:flex" />{/* expect: breakpoint */}
    <p className="page-wide:flex page-mid:grid-cols-2" />{/* expect: breakpoint breakpoint */}
    <p className="has-[>[data-slot=side]:not(:empty)]:grid has-[>[data-slot=side]:empty]:block" />{/* expect: has */}
    <p className="[body:has(main_h1)_&]:hidden [body[data-titled]_&]:hidden" />{/* expect: has */}
    <p className="min-w-0 max-w-md min-h-[2rem] max-h-[70dvh] sm-only grid-cols-[minmax(0,1fr)_auto]" />
    <p className="[@media(hover:none)]:opacity-100 motion-reduce:hidden touch:h-11 pointer-coarse:h-11" />
    <p className="[&>*]:min-w-0 group-data-[size=sm]:h-7 data-[side=top]:mt-1 has-[>svg]:px-2" />
  </>;
}

/* A <button className="text-[11px] md:flex"> in a comment, and "#ffffff", are not code. */
export function Reasons({ save }: { save: () => void }) {
  return <>
    {/* ui-ok: the browser's own file picker has no component */}
    <input type="file" />
    <button type="button" onClick={save} // ui-ok: the whole picture is the target
      className="block">x</button>
    {/* ui-ok: a legend drawn in the size of
      * the mark it explains */}
    <span
      className="rounded-[2px]" />
    <span className="rounded-[2px]">{/* expect: radius */}
      {/* ui-ok: covers its element only, not what is around it */}
      <b className="rounded-[3px]" />
    </span>
    {/* ui-ok: */}{/* expect: reason */}
    <b className="text-[11px]" />{/* expect: size */}
  </>;
}

export const used = [WIDE, STILL, LINE, SOFT, NAMED, SHADOW, made];
