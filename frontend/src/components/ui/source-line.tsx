import type { ReactNode } from "react";
import { LoaderCircle } from "lucide-react";
import { InfoTip } from "@/components/ui/info";
import { cn } from "@/lib/utils";

/**
 * Where a page's numbers come from, in one gray line ("Prices: local
 * long-term daily prices · through the close of Oct 23 ⓘ"). Per-input times
 * and notes open from the ⓘ, so the line never grows; ``attention`` marks
 * the ⓘ when a note inside needs reading.
 */
export function SourceLine({ children, details, busy = false, attention = false, className }: {
  children: ReactNode;
  details?: ReactNode;
  busy?: boolean;
  attention?: boolean;
  className?: string;
}) {
  return (
    <span data-source-line
      className={cn("flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground", className)}>
      {busy && <LoaderCircle className="size-3.5 shrink-0 motion-safe:animate-spin" />}
      <span className="truncate" title={typeof children === "string" ? children : undefined}>
        {children}
      </span>
      {details && (
        <InfoTip side="bottom" className={cn(attention && "text-warn hover:text-warn")}>
          {details}
        </InfoTip>
      )}
    </span>
  );
}
