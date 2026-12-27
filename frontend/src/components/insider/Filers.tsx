import type { ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import type { Schemas } from "@/lib/api-client";
import { leadOwner, readableCase, rolesText } from "@/lib/insider";
import { sourceContext } from "@/lib/navigation";
import { cn } from "@/lib/utils";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

/** A main value with a quieter second line; each line stays on one line. */
function CellLines({ main, sub, className }: {
  main: ReactNode;
  sub?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("min-w-0", className)}>
      <div className="truncate leading-[15px]">{main}</div>
      {sub != null && sub !== false && (
        <div className="truncate text-xs/[15px] text-muted-foreground">{sub}</div>
      )}
    </div>
  );
}

type Owner = Schemas["InsiderOwner"];

/** A link in a row of a list: under a finger the whole row is one target, and the preview it opens
 * has the same link at a finger's size. */
export const rowLink = "touch-input:pointer-events-none";

function stop(event: { stopPropagation: () => void }) {
  event.stopPropagation();
}

/**
 * A joint filing names its first filer and "+N" for the
 * rest, so the row keeps one height. Hovering "+N" lists the other names; a
 * click opens every filer with their roles and links. With ``line`` the first one's
 * roles follow the name while there is room.
 */
export function Filers({ owners, line }: {
  owners: readonly Owner[];
  line?: boolean;
}) {
  const { t } = useTranslation();
  const location = useLocation();
  const { lead, others } = leadOwner(owners);
  if (!lead) return <span className="text-muted-foreground">{line ? t("ui.feed.owner_unknown") : "—"}</span>;
  const link = (owner: Owner, className: string, title?: string) => (
    <Link to={`/people/${owner.id}`} state={sourceContext(location)} onClick={stop}
      className={className} title={title}>
      {readableCase(owner.name)}
    </Link>
  );
  const more = t("ui.feed.more_owners", { count: others.length });
  return (
    <CellLines main={
      <span className="flex min-w-0 items-baseline gap-1">
        {link(lead, cn("truncate font-medium hover:underline", line ? cn("max-w-full shrink-0", rowLink) : "min-w-0"), readableCase(lead.name))}
        {line && lead.roles.length > 0 && <span className="min-w-0 truncate text-caption text-muted-foreground"
          title={rolesText(lead)}>{rolesText(lead)}</span>}
        {others.length > 0 && (
          <Popover>
            <Tooltip>
              <TooltipTrigger asChild>
                <PopoverTrigger onClick={stop} aria-label={more} className={cn(
                  "shrink-0 rounded px-0.5 text-xs text-muted-foreground tabular-nums",
                  "hover:bg-secondary hover:text-foreground", line && rowLink)}>
                  +{others.length}
                </PopoverTrigger>
              </TooltipTrigger>
              <TooltipContent className="max-w-xs">
                {more}: {others.map((owner) => readableCase(owner.name))
                  .join(t("format.item_separator"))}
              </TooltipContent>
            </Tooltip>
            {/* Clicks in the list stay out of the row, which would select it on the chart. */}
            <PopoverContent align="start" className="w-80 p-2" onClick={stop}>
              <p className="px-1 pb-1 text-xs text-muted-foreground">
                {t("ui.trades.joint_filers", { count: owners.length })}
              </p>
              <ul className="max-h-72 overflow-y-auto">
                {[lead, ...others].map((owner) => (
                  <li key={owner.id} className="rounded px-1 py-1 hover:bg-secondary">
                    <CellLines sub={owner.roles.length > 0 && rolesText(owner)}
                      main={link(owner, "font-medium hover:underline")} />
                  </li>
                ))}
              </ul>
            </PopoverContent>
          </Popover>
        )}
      </span>
    } />
  );
}
