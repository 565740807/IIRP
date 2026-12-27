import * as React from "react"
import { cn } from "@/lib/utils"
import { Tooltip as TooltipPrimitive } from "radix-ui"

function TooltipProvider({
  delayDuration = 0,
  ...props
}: React.ComponentProps<typeof TooltipPrimitive.Provider>) {
  return (
    <TooltipPrimitive.Provider
      data-slot="tooltip-provider"
      delayDuration={delayDuration}
      {...props}
    />
  )
}

// A finger's tap on a trigger (its press, its click, or a press that became a scroll), and the
// opening or closing that hover, focus and dismissal ask for.
type Tap = {
  press: () => void
  click: (trigger: Element) => void
  cancel: () => void
  ask: (open: boolean) => void
}
const TapContext = React.createContext<Tap | null>(null)
// How long a press waits for its click before hover and focus decide again.
const TAP_MS = 1000
// A tap on these goes somewhere or opens something of their own; a tip would stay on top of it.
const LEADS = "a[href],[aria-haspopup]"

/**
 * A tip opens on hover or keyboard focus. A finger cannot hover, so on a touch screen a tap on
 * the trigger opens or closes it, and a tap elsewhere, a scroll or Escape closes it. A trigger
 * that is a link or opens a menu only does that; one that opens a dialog gives way to it.
 */
function Tooltip({
  open: given,
  defaultOpen = false,
  onOpenChange,
  ...props
}: React.ComponentProps<typeof TooltipPrimitive.Root>) {
  const [own, setOwn] = React.useState(defaultOpen)
  const open = given ?? own
  const current = React.useRef(open)
  current.current = open
  const change = React.useRef(onOpenChange)
  change.current = onOpenChange
  // From a finger's press until just after its click (the timer that ends it; 0 otherwise), the
  // opening and closing that the press, the focus and the click ask for give way to the tap.
  const tapping = React.useRef(0)
  // The trigger whose tap opened the tip.
  const tapped = React.useRef<Element | null>(null)
  const tap = React.useMemo<Tap>(() => {
    const set = (next: boolean) => {
      setOwn(next)
      change.current?.(next)
    }
    const release = (after: number) => {
      window.clearTimeout(tapping.current)
      tapping.current = after < 0 ? 0 : window.setTimeout(() => { tapping.current = 0 }, after)
    }
    return {
      press: () => release(TAP_MS),
      click: (trigger) => {
        const leads = trigger.matches(LEADS)
        const next = !leads && !current.current
        tapped.current = next ? trigger : null
        if (!leads || current.current) set(next)
        release(0)
      },
      cancel: () => release(-1),
      ask: (next: boolean) => { if (!tapping.current) set(next) },
    }
  }, [])
  // Safari gives a tapped button no focus, so there is none to lose when the tap opened a dialog:
  // the focus landing anywhere else closes the tip.
  React.useEffect(() => {
    if (!open) {
      tapped.current = null
      return
    }
    const moved = ({ target }: FocusEvent) => {
      if (!tapped.current || (target instanceof Node && tapped.current.contains(target))) return
      tapped.current = null
      setOwn(false)
      change.current?.(false)
    }
    document.addEventListener("focusin", moved)
    return () => document.removeEventListener("focusin", moved)
  }, [open])
  return (
    <TapContext.Provider value={tap}>
      <TooltipPrimitive.Root data-slot="tooltip" open={open}
        onOpenChange={tap.ask} {...props} />
    </TapContext.Provider>
  )
}

function TooltipTrigger({
  onPointerDown,
  onPointerCancel,
  onClick,
  ...props
}: React.ComponentProps<typeof TooltipPrimitive.Trigger>) {
  const tap = React.useContext(TapContext)
  const finger = React.useRef(false)
  return (
    <TooltipPrimitive.Trigger
      data-slot="tooltip-trigger"
      onPointerDown={(event) => {
        onPointerDown?.(event)
        finger.current = event.pointerType === "touch"
        if (finger.current) tap?.press()
      }}
      onPointerCancel={(event) => {
        onPointerCancel?.(event)
        if (finger.current) tap?.cancel()
        finger.current = false
      }}
      onClick={(event) => {
        onClick?.(event)
        if (finger.current) tap?.click(event.currentTarget)
        finger.current = false
      }}
      {...props}
    />
  )
}

function TooltipContent({
  className,
  sideOffset = 0,
  children,
  ...props
}: React.ComponentProps<typeof TooltipPrimitive.Content>) {
  return (
    <TooltipPrimitive.Portal>
      <TooltipPrimitive.Content
        data-slot="tooltip-content"
        sideOffset={sideOffset}
        className={cn(
          "z-50 inline-flex w-fit max-w-xs origin-(--radix-tooltip-content-transform-origin) items-center gap-1.5 rounded-md bg-foreground px-3 py-1.5 text-xs text-background has-data-[slot=kbd]:pr-1.5 data-[side=bottom]:slide-in-from-top-2 data-[side=left]:slide-in-from-right-2 data-[side=right]:slide-in-from-left-2 data-[side=top]:slide-in-from-bottom-2 **:data-[slot=kbd]:relative **:data-[slot=kbd]:isolate **:data-[slot=kbd]:z-50 **:data-[slot=kbd]:rounded-sm data-[state=delayed-open]:animate-in data-[state=delayed-open]:fade-in-0 data-[state=delayed-open]:zoom-in-95 data-open:animate-in data-open:fade-in-0 data-open:zoom-in-95 data-closed:animate-out data-closed:fade-out-0 data-closed:zoom-out-95",
          className
        )}
        {...props}
      >
        {children}
        <TooltipPrimitive.Arrow className="z-50 size-2.5 translate-y-[calc(-50%_-_2px)] rotate-45 rounded-[2px] bg-foreground fill-foreground" />
      </TooltipPrimitive.Content>
    </TooltipPrimitive.Portal>
  )
}

export { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger }
