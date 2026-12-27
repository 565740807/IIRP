/// <reference types="vite/client" />
import type { ReactNode } from "react";
import type { TickerMark } from "@/lib/tickerMarks";
import type { ResultExtension } from "@/lib/resultExtensions";
import type { WatchlistSignalSource } from "@/lib/watchlistSignals";
import { registerFeatures, type FeatureModule } from "@/lib/featureRegistry";
import type { GuestAccess } from "@/lib/access";
import { coreNamespaces } from "@/generated/core-namespaces";
import { CORE_SECTIONS, CORE_TABS } from "@/lib/coreSections";
import type { Section, SectionTab } from "@/lib/sections";

/**
 * Optional features: each directory under features/ with an index.tsx adds its
 * routes, its places in the top bar and its own translations (locales/<language>.json).
 * A checkout without such a directory simply has no such page.
 */
export type Feature = {
  /** Its page title is ui.page.<key>. */
  key: string;
  /** The path prefix of the feature's pages. */
  path: string;
  /** ``guest: "read"`` opens a page to the read-only guest entry; other pages tell a guest they are unavailable. */
  routes: { path: string; element: ReactNode; guest?: GuestAccess }[];
  /** Sections of the top bar its pages need beside the application's own; features that share
   * one declare it alike. */
  sections?: readonly Section[];
  /** Its pages' places in the sections; without one a page is reached from links elsewhere. */
  tabs?: readonly SectionTab[];
  /** Links in a calendar event's panel, by the event's key: the address and its message key,
   * loaded with the entry. */
  calendarLinks?: Readonly<Record<string, { to: string; label: string }>>;
  /** A small mark beside stock codes on shared pages (see lib/tickerMarks). */
  tickerMark?: TickerMark;
  /** Marks beside watched stocks in the side panel (see lib/watchlistSignals). */
  watchlistSignals?: WatchlistSignalSource;
};

const modules = import.meta.glob<FeatureModule>("./features/*/index.tsx", { eager: true });
// The browser suite's test features (frontend/e2e/features), built in for its own run only.
const testFeatures = import.meta.env.VITE_E2E_FEATURES === "1"
  ? import.meta.glob<FeatureModule>("../e2e/features/*/index.tsx", { eager: true }) : {};
const registered = registerFeatures({ ...modules, ...testFeatures }, coreNamespaces,
  { sections: CORE_SECTIONS, tabs: CORE_TABS });
export const FEATURES: Feature[] = registered.features;

/** The top bar's sections with the pages under each. */
export const SECTIONS = registered.sections;

/** Marks beside stock codes, one per feature that has one. */
export const TICKER_MARKS: TickerMark[] = FEATURES.flatMap((feature) => (feature.tickerMark ? [feature.tickerMark] : []));

/** Watchlist mark sources, one per module that has one, in the modules' order. */
export const WATCHLIST_SIGNALS: readonly WatchlistSignalSource[] = registered.watchlistSignals;

/** Optional providers for result interaction and adjacent content. */
export const RESULT_EXTENSIONS: ResultExtension[] = registered.resultExtensions;
/** Optional views of a calendar event's windows (see lib/calendarExtensions). */
export const CALENDAR_EXTENSIONS = registered.calendarExtensions;

export const ENTITY_EXTENSIONS = registered.entityExtensions;
export const SEARCH_EXTENSIONS = registered.searchExtensions;
export const SHELL_EXTENSIONS = registered.shellExtensions;
export const SETTINGS_EXTENSIONS = registered.settingsExtensions;
export const DATA_EXTENSIONS = registered.dataExtensions;
/** Controls beside an insider's name, one per module that has one. */
export const PERSON_ACTIONS = registered.personActions;
/** Lines about the market, one per module that has one, in their order. */
export const MARKET_NOTES = registered.marketNotes;
/** Views features add to the sectors page. */
export const SECTOR_VIEWS = registered.sectorViews;
/** Sentences on who else receives the SEC contact, by message key. */
export const SEC_CONTACT_NOTES = registered.secContactNotes;
