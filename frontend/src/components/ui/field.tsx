import { createContext, useContext, useId, useMemo, useRef, type ComponentProps, type MouseEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { CircleAlert } from "lucide-react";
import { cn } from "@/lib/utils";
import { focusStyle, reachStyle } from "@/components/ui/control";

type FieldLinks = { id?: string; labelId: string; describedBy?: string; invalid: boolean };
const FieldContext = createContext<FieldLinks | null>(null);

type Linked = { id?: string; "aria-describedby"?: string; "aria-invalid"?: unknown };

/** What a control inside a Field takes from it: its id, its note and its error. Its own props win. */
export function useFieldProps<P extends Linked>(props: P): P {
  const field = useContext(FieldContext);
  if (!field) return props;
  return {
    ...props,
    id: props.id ?? field.id,
    "aria-describedby": props["aria-describedby"] ?? field.describedBy,
    "aria-invalid": props["aria-invalid"] ?? (field.invalid || undefined),
  };
}

/** The same for a group of buttons, which a <label> cannot name. */
export function useFieldGroup() {
  const field = useContext(FieldContext);
  return field ? { "aria-labelledby": field.labelId, "aria-describedby": field.describedBy } : {};
}

/**
 * One setting: its name and note, the control, a way back to the default and what is wrong with
 * the value. The control in it is named and described by it. ``group``: several controls in one
 * field (a range), each with an aria-label of its own. ``stack``: the control under the name, over
 * the whole width; otherwise beside it, and under it where there is no room. ``changed``: a bar at
 * its edge, for a value that differs from what it started from; ``was`` says that value. Other
 * attributes (data-*) go to the outermost element.
 */
export function Field({ name, note, error, onReset, changed = false, was, group = false, stack = false,
  className, children, ...props }: Omit<ComponentProps<"div">, "id" | "role"> & {
  name: ReactNode;
  note?: ReactNode;
  /** What is wrong; several things each on a line of their own. */
  error?: ReactNode | readonly string[];
  /** Given while the value differs from the default. */
  onReset?: () => void;
  changed?: boolean;
  was?: ReactNode;
  group?: boolean;
  stack?: boolean;
  className?: string;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const id = useId();
  const labelId = `${id}-name`, noteId = `${id}-note`, errorId = `${id}-error`, resetId = `${id}-reset`;
  const wrong = (Array.isArray(error) ? error : [error]).filter(Boolean) as ReactNode[];
  const invalid = wrong.length > 0;
  const describedBy = [(note || was) && noteId, invalid && errorId].filter(Boolean).join(" ") || undefined;
  // Of a group its controls take only that it is wrong: each has a name of its own.
  const links = useMemo(() => (group ? { labelId, invalid } : { id, labelId, describedBy, invalid }),
    [group, id, labelId, describedBy, invalid]);
  const controls = useRef<HTMLDivElement>(null);
  const reset = (event: MouseEvent) => {
    // The button goes away with the change: a reader at the keyboard goes on from the control.
    if (event.detail === 0) {
      const box = controls.current;
      (box?.querySelector<HTMLElement>("[data-chosen]")
        ?? box?.querySelector<HTMLElement>("input, select, textarea, button"))?.focus();
    }
    onReset?.();
  };
  const Name = group ? "span" : "label";
  return (
    <div {...props} data-slot="field" data-invalid={invalid || undefined} data-changed={changed || undefined}
      {...(group && { role: "group", "aria-labelledby": labelId, "aria-describedby": describedBy })}
      className={cn("relative flex min-w-0 gap-x-4 gap-y-1.5",
        changed && "before:absolute before:inset-y-0 before:-left-2.5 before:w-0.5 before:rounded-full before:bg-foreground",
        stack ? "flex-col" : "flex-wrap items-center", className)}>
      <div className={cn("min-w-0", !stack && "flex-[1_1_12rem]")}>
        <div className="flex flex-wrap items-baseline gap-x-2 text-body">
          <Name id={labelId} htmlFor={group ? undefined : id} className="font-medium">{name}</Name>
          {onReset && (
            <button type="button" id={resetId} aria-labelledby={`${resetId} ${labelId}`} onClick={reset}
              className={cn("rounded-sm text-caption text-muted-foreground underline underline-offset-2",
                "hover:text-foreground", focusStyle, reachStyle)}>
              {t("ui.field.reset")}
            </button>
          )}
        </div>
        {(note || was) && (
          <p id={noteId} className="text-caption text-muted-foreground">{note}{note && was && " "}{was}</p>
        )}
      </div>
      <div ref={controls} className={cn("flex max-w-full min-w-0 flex-wrap items-center gap-2", stack && "w-full")}>
        <FieldContext.Provider value={links}>{children}</FieldContext.Provider>
      </div>
      {/* In the page from the start, so that a screen reader says a message put into it. */}
      <p id={errorId} role="status" className="basis-full text-caption text-destructive empty:absolute">
        {wrong.map((text, index) => (
          <span key={index} className="block">
            <CircleAlert className="mr-1 inline size-3.5 align-[-2px]" aria-hidden />{text}
          </span>
        ))}
      </p>
    </div>
  );
}
