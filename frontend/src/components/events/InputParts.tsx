import { useEffect, useState, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";

/** A titled part of the conditions; the parts are set apart by a line (see EventInputs). */
export function Part({ title, children }: { title: ReactNode; children: ReactNode }) {
  return (
    <section className="space-y-2.5">
      <h3 className="flex items-center gap-1 text-block font-semibold">{title}</h3>
      {children}
    </section>
  );
}

/** A part few readers need: folded until it is asked for, or until ``open`` turns true. */
export function FoldedPart({ title, open, children }: { title: ReactNode; open: boolean; children: ReactNode }) {
  const [shown, setShown] = useState(open);
  useEffect(() => { if (open) setShown(true); }, [open]);
  return (
    <section className="space-y-4">
      <h3>
        <Button variant="link" size="control" aria-expanded={shown} onClick={() => setShown(!shown)}
          className="h-auto min-h-control px-0 text-left text-block font-semibold whitespace-normal text-foreground">
          <ChevronDown className={cn("transition-transform", !shown && "-rotate-90")} />{title}
        </Button>
      </h3>
      {shown && children}
    </section>
  );
}
