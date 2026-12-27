export const OPEN_SETTINGS = "iirp:open-settings";

/** Open one section of the settings from anywhere on a page: beside it, or in its place on the settings page. */
export function openSettings(section: string) {
  window.dispatchEvent(new CustomEvent<string>(OPEN_SETTINGS, { detail: section }));
}

/** Where a section of the settings stands on the settings page. */
export const settingAnchor = (section: string) => `setting-${section}`;
