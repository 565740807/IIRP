import { createContext, useContext, type ComponentType } from "react";

/**
 * What a feature lets the reader do with a person beside the name, on shared pages that name an
 * insider: its FeatureModule.personAction. ``id`` is the SEC number (CIK). Without such a feature
 * nothing is drawn.
 */
export type PersonAction = ComponentType<{ id: string; name: string }>;

/** The installed features' actions; provided once by the application. */
export const PersonActionSources = createContext<readonly PersonAction[]>([]);

export function PersonActions({ id, name }: { id: string; name: string }) {
  return useContext(PersonActionSources).map((Action, index) => <Action key={index} id={id} name={name} />);
}
