import { useState } from "react";
import { useTranslation } from "react-i18next";
import { XIcon } from "lucide-react";
import { cn } from "@/lib/utils";
import { focusStyle, reachStyle } from "@/components/ui/control";

/**
 * A short list typed one by one: numbers of days, codes. Enter, a comma, a space or leaving the box adds
 * what is typed; × takes one out. Enter with nothing typed is left to the form around it.
 * `inherited`: what holds while the list is left empty, in gray until the reader changes it.
 */
export function TokenInput({ values, onValues, inherited = [], label, placeholder, invalid = false,
  numeric = false, className, ...props }: {
  values: readonly string[] | null;
  onValues: (values: string[]) => void;
  inherited?: readonly string[];
  label: string;
  placeholder?: string;
  invalid?: boolean;
  numeric?: boolean;
  className?: string;
  [data: `data-${string}`]: unknown;
}) {
  const { t } = useTranslation();
  const [text, setText] = useState("");
  const shown = values ?? inherited;
  const add = () => {
    const parts = text.split(/[,，\s]+/).filter(Boolean);
    if (!parts.length) return;
    onValues([...shown, ...parts]);
    setText("");
  };
  return (
    <span data-slot="token-input" aria-invalid={invalid || undefined} {...props}
      className={cn("inline-flex min-h-control max-w-full min-w-0 flex-wrap items-center gap-1.5 rounded-control",
        "border border-input bg-popover px-1.5 py-1 text-table aria-invalid:border-destructive",
        "focus-within:outline-2 focus-within:-outline-offset-1 focus-within:outline-ring",
        values === null && "text-muted-foreground", className)}>
      {shown.map((value, index) => (
        <span key={`${value}-${index}`} data-token={value}
          className="inline-flex max-w-full items-center gap-1 rounded-sm bg-muted py-0.5 pr-1 pl-2 tabular-nums">
          <span className="truncate" title={value}>{value}</span>
          <button type="button" aria-label={t("ui.token.remove", { value })}
            onClick={() => onValues(shown.filter((_, other) => other !== index))}
            className={cn("inline-grid size-4 place-items-center rounded-sm text-muted-foreground touch-hit",
              "[--touch-hit-x:12px] [--touch-hit-y:14px] hover:text-foreground", focusStyle)}>
            <XIcon className="size-3" />
          </button>
        </span>
      ))}
      <input type="text" inputMode={numeric ? "decimal" : undefined} autoComplete="off" aria-label={label}
        value={text} placeholder={placeholder} data-field-input
        onChange={(event) => setText(event.target.value)} onBlur={add}
        onKeyDown={(event) => {
          if (event.key !== "Enter" && event.key !== "," || event.nativeEvent.isComposing) return;
          if (event.key === "Enter" && !text.trim()) return;
          event.preventDefault();
          add();
        }}
        className={cn("h-6 w-16 min-w-12 flex-1 bg-transparent px-1 text-entry outline-none", reachStyle)} />
    </span>
  );
}
