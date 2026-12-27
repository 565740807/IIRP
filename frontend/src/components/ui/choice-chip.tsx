import { useState, type KeyboardEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Check } from "lucide-react";
import { menuTarget } from "@/lib/menuKeys";
import { cn } from "@/lib/utils";
import { Chip } from "@/components/ui/chip";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";

/** ``group``: a heading over the choices that share it, which follow each other. */
export type Choice<T extends string = string> = { value: T; label: string; title?: string; group?: string };

/**
 * A filter with one of several values: a Chip that says the value, and the choices under it as a
 * menu (arrow keys, Home and End move, Enter chooses). ``note`` explains them below; ``facet``
 * names the filter for tests.
 */
export function ChoiceChip<T extends string>({ label, value, options, onValue, changed, note, facet, disabled, className }: {
  label: string;
  value: T;
  options: readonly Choice<T>[];
  onValue: (value: T) => void;
  changed?: boolean;
  note?: ReactNode;
  facet?: string;
  disabled?: boolean;
  className?: string;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const shown = options.find((option) => option.value === value)?.label ?? value;
  // The chosen one takes the focus on opening; the others are reached by arrow keys.
  const focused = Math.max(0, options.findIndex((option) => option.value === value));
  const move = (event: KeyboardEvent<HTMLDivElement>) => {
    const items = [...event.currentTarget.querySelectorAll<HTMLElement>("[role=menuitemradio]")];
    const target = menuTarget(event.key, items.indexOf(document.activeElement as HTMLElement), items.length);
    if (target === null) return;
    event.preventDefault();
    items[target].focus();
  };
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Chip menu data-facet={facet} disabled={disabled} label={label} value={shown} changed={changed}
          className={className} aria-label={t("ui.filter.chip", { name: label, value: shown })} />
      </PopoverTrigger>
      <PopoverContent align="start" className="w-auto max-w-[calc(100vw-1rem)] min-w-40 rounded-control p-1">
        <div role="menu" aria-label={label} onKeyDown={move} className="max-h-80 overflow-y-auto">
          {options.map((option, position) => (
            <div key={option.value} role="none">
              {option.group && option.group !== options[position - 1]?.group && (
                <p className="px-2.5 pt-2 pb-1 text-caption text-muted-foreground">{option.group}</p>
              )}
              <button type="button" role="menuitemradio" title={option.title} data-value={option.value}
                aria-checked={option.value === value} tabIndex={position === focused ? 0 : -1}
                onClick={() => { onValue(option.value); setOpen(false); }}
                className={cn("flex min-h-control w-full items-center gap-2 rounded-md px-2.5 text-left text-table",
                  "transition-colors duration-press hover:bg-accent focus-visible:bg-accent focus-visible:outline-none")}>
                <Check aria-hidden className={cn("size-3.5 shrink-0", option.value !== value && "invisible")} />
                {option.label}
              </button>
            </div>
          ))}
        </div>
        {note && (
          <div className="mt-1 max-w-72 border-t px-2.5 pt-2 pb-1.5 text-caption text-muted-foreground">{note}</div>
        )}
      </PopoverContent>
    </Popover>
  );
}
