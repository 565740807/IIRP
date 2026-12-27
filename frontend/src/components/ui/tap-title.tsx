import { useEffect, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import { Popover as PopoverPrimitive } from "radix-ui";

// A tap on these does what they do (a row to choose opens its details); their own tips open on a
// tap (see tooltip.tsx).
const CONTROLS = "a,button,input,select,textarea,label,summary,[role=button],"
  + "[role=row][aria-selected],[data-slot=tooltip-trigger],[data-tap-title]";

type Hidden = { element: HTMLElement; text: string };

/** What a title, or a line cut off with an ellipsis, keeps from a finger. */
function hiddenText(target: Element): Hidden | null {
  const titled = target.closest<HTMLElement>("[title]");
  // A title that only repeats what is shown in full tells nothing new.
  const told = titled?.title === target.textContent?.trim()
    && target.scrollWidth <= target.clientWidth;
  if (titled?.title && !told) return { element: titled, text: titled.title };
  const line = target.closest<HTMLElement>(".truncate");
  return line && line.scrollWidth > line.clientWidth
    ? { element: line, text: line.textContent ?? "" } : null;
}

/**
 * A finger cannot hover, so on a touch screen a tap on text with a title, or on a line cut off
 * with an ellipsis, shows the full text in a bubble beside it; another tap on it, a tap
 * elsewhere, Escape or another page closes it. Mounted once, it serves every page and dialog.
 * Controls keep their own tap, and a mouse sees the titles as before.
 */
export function TapTitles() {
  const { pathname, search } = useLocation();
  // The bubble belongs to the address it opened on.
  const address = pathname + search;
  const [shown, setShown] = useState<(Hidden & { address: string }) | null>(null);
  const here = useRef(address);
  here.current = address;
  // A tap that picked a text: the closing its click asks for (outside the open bubble) waits.
  const picked = useRef(false);
  useEffect(() => {
    let finger = false;
    const press = (event: PointerEvent) => { finger = event.pointerType === "touch"; };
    const click = (event: MouseEvent) => {
      const target = event.target;
      if (!finger || !(target instanceof Element) || target.closest(CONTROLS)) return;
      const found = hiddenText(target);
      if (!found?.text) return;
      picked.current = true;
      window.setTimeout(() => { picked.current = false; });
      setShown((open) => open?.element === found.element && open.address === here.current
        ? null : { ...found, address: here.current });
    };
    document.addEventListener("pointerdown", press, true);
    document.addEventListener("click", click);
    return () => {
      document.removeEventListener("pointerdown", press, true);
      document.removeEventListener("click", click);
    };
  }, []);
  if (!shown || shown.address !== address) return null;
  return (
    <PopoverPrimitive.Root open onOpenChange={(open) => !open && !picked.current && setShown(null)}>
      <PopoverPrimitive.Anchor virtualRef={{ current: shown.element }} />
      <PopoverPrimitive.Portal>
        {/* Focus stays where the tap put it, on opening and on closing. */}
        <PopoverPrimitive.Content data-tap-title role="status" side="top" sideOffset={4}
          collisionPadding={8} hideWhenDetached
          onOpenAutoFocus={(event) => event.preventDefault()}
          onCloseAutoFocus={(event) => event.preventDefault()}
          className="z-50 max-w-xs rounded-md bg-foreground px-3 py-1.5 text-sm break-words text-background">
          {shown.text}
        </PopoverPrimitive.Content>
      </PopoverPrimitive.Portal>
    </PopoverPrimitive.Root>
  );
}
