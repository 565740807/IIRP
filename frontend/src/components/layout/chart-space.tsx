import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

/**
 * The room for a chart in a block: what the block has left, at least enough to read it. Its height
 * is set whatever the block's is, so a chart as high as its room (`height="100%"`) always is.
 */
export function ChartSpace({ size = "normal", className, children }: {
  size?: "normal" | "tall"; className?: string; children: ReactNode;
}) {
  return (
    <div className={cn("relative flex-1", size === "tall" ? "min-h-80" : "min-h-[220px]", className)}>
      <div className="absolute inset-0">{children}</div>
    </div>
  );
}
