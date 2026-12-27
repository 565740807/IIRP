import type { Feature } from "@/features";
import type { ResultExtension } from "./resultExtensions";
import type { CalendarExtension } from "./calendarExtensions";
import type { EntityExtension } from "./entityExtensions";
import type { SearchExtension } from "./searchExtensions";
import type { PageExtension } from "./pageExtensions";
import { registerMarkKinds, type MarkKindEntry, type WatchlistSignalSource } from "./watchlistSignals";
import type { MarketNote } from "./marketNotes";
import type { PersonAction } from "./personActions";
import { isOpenToGuests, openToGuests } from "./access";
import { sectorTab } from "./coreSections";
import { sectionsOf, type Section, type SectionTab } from "./sections";
import type { SectorView } from "./sectorViews";

/**
 * Contributions a module may open to guests through its ``guest`` export. The settings and data
 * sections and the watchlist marks are the owner's own and never shown to guests.
 */
export type GuestContribution = "shellExtension" | "entityExtension" | "searchExtension" | "resultExtension" | "calendarExtension" | "marketNote" | "tickerMark" | "personAction" | "sectorView";

/**
 * A module's exports; ``watchlistSignals`` adds side-panel marks without a page of its own and
 * ``markKinds`` its own kinds of them (see lib/watchlistSignals), ``marketNote`` a line on the
 * pages that sum up the market (see lib/marketNotes), ``personAction`` a control beside an
 * insider's name (see lib/personActions), ``sectorView`` a tab of the
 * sectors page (see lib/sectorViews), ``secContactNote`` the key of a sentence, loaded with
 * the entry, that names who else receives the SEC contact, ``guest`` the contributions a guest's
 * pages mount (none without it; see lib/access).
 */
export type FeatureModule = { feature?: Feature; resultExtension?: ResultExtension; calendarExtension?: CalendarExtension; entityExtension?: EntityExtension; searchExtension?: SearchExtension; shellExtension?: PageExtension; settingsExtension?: PageExtension; dataExtension?: PageExtension; watchlistSignals?: WatchlistSignalSource; markKinds?: readonly MarkKindEntry[]; marketNote?: MarketNote; secContactNote?: string; personAction?: PersonAction; sectorView?: SectorView; guest?: readonly GuestContribution[] };

/** Match the router's case-insensitive paths, ignoring parameter names and trailing slashes. */
function routeKey(path: string) {
  return path.toLowerCase().replace(/:[^/]+/g, ":").replace(/\/+$/, "") || "/";
}

/** A feature's tab is open to whom the page it shows is, unless the tab says otherwise. */
const withAccess = (feature: Feature) => (feature.tabs ?? []).map((tab): SectionTab => ({
  ...tab, guest: tab.guest ?? feature.routes.find((route) => routeKey(route.path) === routeKey(tab.path))?.guest,
}));

/** Validate existing module exports before exposing any contributions. */
export function registerFeatures(modules: Record<string, FeatureModule>, coreNamespaces: readonly string[],
  core: { sections: readonly Section[]; tabs: readonly SectionTab[] } = { sections: [], tabs: [] }) {
  const keys = new Set<string>();
  const paths = new Set<string>();
  const routes = new Set<string>();
  const namespaces = new Set(coreNamespaces);
  const providers = new Set<ResultExtension>();
  const features: Feature[] = [];
  const resultExtensions: ResultExtension[] = [];
  const calendarExtensions: CalendarExtension[] = [];
  const entityExtensions: EntityExtension[] = [];
  const searchExtensions: SearchExtension[] = [];
  const shellExtensions: PageExtension[] = [];
  const settingsExtensions: PageExtension[] = [];
  const dataExtensions: PageExtension[] = [];
  const watchlistSignals: WatchlistSignalSource[] = [];
  const secContactNotes: string[] = [];
  const marketNotes: MarketNote[] = [];
  const personActions: PersonAction[] = [];
  const sectorViews: SectorView[] = [];
  const noteIds = new Set<string>();
  const contributions = new Map<string, Set<unknown>>();
  function claim<T>(seen: Set<T>, kind: string, key: T) {
    if (seen.has(key)) throw new Error(`extensions.registration_conflict:${kind}:${String(key)}`);
    seen.add(key);
  }
  for (const [path, module] of Object.entries(modules).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))) {
    const namespace = /\/features\/([^/]+)\/index\.tsx$/.exec(path)?.[1];
    if (!namespace) throw new Error(`extensions.namespace_invalid:${path}`);
    claim(namespaces, "namespace", namespace);
    if (module.feature) {
      const feature = module.feature;
      claim(keys, "key", feature.key);
      if (feature.key !== namespace) throw new Error(`extensions.namespace_invalid:${feature.key}`);
      claim(paths, "path", routeKey(feature.path));
      for (const route of feature.routes) claim(routes, "route", routeKey(route.path));
      features.push(feature);
      if (feature.watchlistSignals) watchlistSignals.push(feature.watchlistSignals);
    }
    if (module.watchlistSignals) watchlistSignals.push(module.watchlistSignals);
    if (module.markKinds) registerMarkKinds(module.markKinds);
    for (const [name, values] of [
      ["entityExtension", entityExtensions], ["searchExtension", searchExtensions],
      ["calendarExtension", calendarExtensions],
      ["shellExtension", shellExtensions], ["settingsExtension", settingsExtensions], ["dataExtension", dataExtensions],
      ["personAction", personActions],
    ] as const) {
      const value = module[name];
      if (!value) continue;
      const seen = contributions.get(name) ?? new Set<unknown>();
      claim(seen, name, value);
      contributions.set(name, seen);
      (values as unknown[]).push(value);
    }
    if (module.secContactNote) secContactNotes.push(module.secContactNote);
    if (module.marketNote) {
      claim(noteIds, "marketNote", module.marketNote.id);
      marketNotes.push(module.marketNote);
    }
    if (module.sectorView) sectorViews.push(module.sectorView);
    if (module.resultExtension) {
      claim(providers, "resultExtension", module.resultExtension);
      resultExtensions.push(module.resultExtension);
    }
    for (const name of module.guest ?? []) {
      const value = name === "tickerMark" ? module.feature?.tickerMark : module[name];
      if (!value) throw new Error(`extensions.guest_invalid:${namespace}:${name}`);
      openToGuests(value);
    }
  }
  const sections = sectionsOf([...core.sections, ...features.flatMap((feature) => feature.sections ?? [])],
    [...core.tabs, ...features.flatMap(withAccess), ...sectorViews.map((view): SectionTab => ({
      ...sectorTab(view.id, view.order, [view.id], "own"), guest: isOpenToGuests(view) ? "read" : undefined }))]);
  return { features, sections, watchlistSignals, resultExtensions, calendarExtensions, entityExtensions, searchExtensions, shellExtensions, settingsExtensions, dataExtensions, personActions, sectorViews, secContactNotes, marketNotes: marketNotes.sort((a, b) => a.order - b.order) };
}
