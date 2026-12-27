import { useRef, useState } from "react";
import { useMutation } from "@tanstack/react-query";

/** The text in the paste box; the page keeps it, so another tab or a reload does not lose it. */
export type PastedText = readonly [string, (text: string) => void];

/**
 * The pasted answer from its check to its save. A preview, and what is saved from it, always
 * belongs to the text in the box: the check of a text edited meanwhile shows nothing, and an
 * answer pasted while the last one is being saved stays.
 */
export function usePastedAnswer<Preview, Result>([text, setText]: PastedText, { check, store, message, onSaved }: {
  check: (text: string) => Promise<Preview>; store: (text: string) => Promise<Result>;
  message: (result: Result) => string; onSaved: () => void;
}) {
  const [checked, setChecked] = useState<{ text: string; preview: Preview } | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const latest = useRef(text);
  latest.current = text;
  const validate = useMutation({
    mutationFn: check,
    onSuccess: (preview, pasted) => {
      if (latest.current === pasted) setChecked({ text: pasted, preview });
    },
  });
  const save = useMutation({
    mutationFn: store,
    onSuccess: (result, pasted) => {
      setSaved(message(result));
      setChecked((current) => current?.text === pasted ? null : current);
      if (latest.current === pasted) setText("");
      onSaved();
    },
  });
  return {
    paste: {
      text, checking: validate.isPending, error: validate.error, checked: checked?.preview ?? null,
      onText: (value: string) => {
        setText(value);
        setSaved(null);
        if (checked && value !== checked.text) setChecked(null);
        // An error is about the text that was sent.
        if (!validate.isPending) validate.reset();
        if (!save.isPending) save.reset();
      },
      onCheck: () => { setSaved(null); validate.mutate(text); },
    },
    preview: {
      preview: checked?.preview ?? null, saving: save.isPending, error: save.error, saved,
      onSave: () => { if (checked) save.mutate(checked.text); }, onCancel: () => setChecked(null),
    },
  };
}
