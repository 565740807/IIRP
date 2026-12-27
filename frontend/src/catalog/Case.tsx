/// <reference types="vite/client" />
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { cn } from "../lib/utils";

type Words = Record<"en" | "zh", Record<string, string>>;
const words = import.meta.glob<Words>("./locales/*.json", { eager: true, import: "default" });

/**
 * The words of one example, from locales/<name>.json: { "en": { … }, "zh": { … } }, the same keys
 * in both (tests/catalog.test.mjs). They are sample text and stay out of the app's dictionaries.
 */
export function useText(name: string) {
  const { i18n } = useTranslation();
  const own = words[`./locales/${name}.json`]?.[i18n.language === "zh" ? "zh" : "en"];
  return (key: string) => {
    if (own?.[key] === undefined) throw new Error(`src/catalog/locales/${name}.json has no "${key}"`);
    return own[key];
  };
}

/** One variant or state of a component, named above it. `wide` gives it the whole row. */
export function Case({ name, wide = false, className, children }: {
  name: string; wide?: boolean; className?: string; children: ReactNode;
}) {
  return (
    // check-chunks.mjs looks for this attribute: the application's build must not have it.
    <figure data-catalog={name} className={cn("min-w-0 space-y-2", wide && "col-span-full")}>
      <figcaption className="text-caption text-muted-foreground">{name}</figcaption>
      <div className={cn("flex min-w-0 flex-wrap items-center gap-3", className)}>{children}</div>
    </figure>
  );
}
