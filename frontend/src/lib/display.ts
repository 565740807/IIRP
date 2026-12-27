import { useEffect } from "react";
import { useIsMutating, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { client, unwrap } from "./api-client";
import { setColorChoice } from "./colors";
import { setFont, useFont, type Font } from "./font";
import { setTheme, useTheme, type Theme } from "./theme";

export const DISPLAY_KEY = ["display"];
/** What is shown the moment it is chosen and then saved, by its field in the settings. */
type Shown = { theme: Theme; font: Font };
const saveKey = (field: keyof Shown) => ["display", field];

/** Shows the saved value of a field. One just chosen stands until its save has ended: then the
 * saved one does, the new one or, when it could not be saved, the one before. */
function useSaved<Field extends keyof Shown>(field: Field, value: Shown[Field] | undefined, show: (value: Shown[Field]) => void) {
  const saving = useIsMutating({ mutationKey: saveKey(field) }) > 0;
  useEffect(() => { if (value && !saving) show(value); }, [value, saving, show]);
}

/** The instance's display settings; apply the saved theme, font and colors as soon as they arrive. */
export function useDisplaySettings() {
  const query = useQuery({ queryKey: DISPLAY_KEY, queryFn: () => unwrap(client.GET("/api/v1/display")), staleTime: 60_000 });
  const colors = query.data?.colors;
  useEffect(() => { if (colors) setColorChoice(colors); }, [colors]);
  useSaved("theme", query.data?.theme, setTheme);
  useSaved("font", query.data?.font, setFont);
  return query;
}

function useChoice<Field extends keyof Shown>(field: Field, show: (value: Shown[Field]) => void) {
  const queryClient = useQueryClient();
  const save = useMutation({
    mutationKey: saveKey(field),
    // One after another: the last choice is the one kept.
    scope: { id: "display-shown" },
    mutationFn: (next: Shown[Field]) => unwrap(client.PUT("/api/v1/display", { body: { [field]: next } })),
    onSuccess: (data) => queryClient.setQueryData(DISPLAY_KEY, data),
  });
  const choose = (next: Shown[Field]) => { show(next); save.mutate(next); };
  return { choose, save };
}

/** The theme in use and a way to choose another, shown at once and saved for every browser. */
export function useThemeChoice() {
  return { theme: useTheme(), ...useChoice("theme", setTheme) };
}

/** The same for the font. */
export function useFontChoice() {
  return { font: useFont(), ...useChoice("font", setFont) };
}
