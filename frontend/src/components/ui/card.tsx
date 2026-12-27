import { useId, useImperativeHandle, useRef, useState, type ReactNode, type Ref } from "react";
import { Link, type To } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { LoaderCircle, Maximize2 } from "lucide-react";
import { useBoxScroll } from "@/lib/boxScroll";
import { cn } from "@/lib/utils";
import { IconButton } from "@/components/ui/icon-button";
import { InfoTip } from "@/components/ui/info";
import { LargeView, opensLargeView } from "@/components/ui/large-view";

/** The "… →" of a block; without a destination yet (null) it shows the same words unlinked. */
export type More = { to: To | null; label: ReactNode; state?: unknown };

// As tall as a control for a finger or a mouse, without making the title's line taller.
const REACH = "-my-1.5 inline-flex h-control items-center";
const MORE = cn(REACH, "min-w-control justify-end whitespace-nowrap text-caption",
  "text-muted-foreground");

function MoreLink({ to, label, state }: More) {
  if (to === null)
    return <span data-card-more aria-disabled="true" className={MORE}>{label} →</span>;
  return (
    <Link to={to} state={state} data-card-more
      className={cn(MORE, "transition-colors duration-press hover:text-foreground")}>
      {label} →
    </Link>
  );
}

/**
 * One block of a page, set apart by its background: a title, its controls, "… →" to the full view
 * at the top right, and the content. Its `id` is the anchor that finds and highlights it. While
 * it shows what was read before the page opened and reads it again (`updating`, see
 * useUpdating), a small mark says so beside the title.
 */
export function Card({
  title, id, level = 2, plain = false, note, info, updating, actions, more, scroll = false, zoom,
  onZoom, zoomOnClick = false, className, bodyClassName, bodyRef, children,
}: {
  title: ReactNode;
  id?: string;
  /** The heading's level: 3 for a block inside a titled part of the page. */
  level?: 2 | 3;
  /** No ground of its own, for the parts of one card: a line sets it apart from the one above. */
  plain?: boolean;
  /** Gray words after the title: the unit, the range, the date. */
  note?: ReactNode;
  /** The explanation behind an ⓘ. */
  info?: ReactNode;
  updating?: boolean;
  /** Switches and buttons at the right of the title. */
  actions?: ReactNode;
  more?: More;
  /**
   * The content scrolls inside: only where the layout sets the block's height. With an `id` the
   * way back to the page finds it where it was.
   */
  scroll?: boolean;
  /** A button for the large view: of the same content (true), or of another drawing of it. */
  zoom?: true | ReactNode;
  /** The button alone, for a page that keeps its own LargeView (for example in the address). */
  onZoom?: () => void;
  /** A click on the block, beside its links and controls, opens the large view too. */
  zoomOnClick?: boolean;
  className?: string;
  bodyClassName?: string;
  bodyRef?: Ref<HTMLDivElement>;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const own = useId();
  const heading = `${id ?? own}-title`;
  const [large, setLarge] = useState(false);
  const body = useRef<HTMLDivElement>(null);
  useImperativeHandle(bodyRef, () => body.current!, []);
  useBoxScroll(body, scroll ? id : undefined);
  const enlarge = onZoom ?? (zoom ? () => setLarge(true) : undefined);
  const Heading = level === 3 ? "h3" : "h2";
  return (
    <section id={id} data-card={id ?? ""} aria-labelledby={heading} tabIndex={id ? -1 : undefined}
      onClick={enlarge && zoomOnClick
        ? (event) => { if (opensLargeView(event)) enlarge(); } : undefined}
      className={cn("flex min-w-0 flex-col rounded-block outline-none",
        "scroll-mt-[calc(var(--bar-height,3.5rem)+1rem)]",
        "data-[highlight]:ring-2 data-[highlight]:ring-primary",
        plain
          ? "[[data-card]+&]:mt-block-y [[data-card]+&]:rounded-t-none [[data-card]+&]:border-t [[data-card]+&]:pt-block-y"
          : "bg-card px-block-x py-block-y [--list-ground:var(--card)]",
        scroll && "min-h-0", enlarge && zoomOnClick && "cursor-pointer", className)}>
      <header className="mb-2.5 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
        <div className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-1">
          <Heading id={heading} className="text-block font-semibold">{title}</Heading>
          {note && <span className="text-caption text-muted-foreground">{note}</span>}
          {info && <InfoTip className="self-center">{info}</InfoTip>}
          {updating && (
            <span data-card-updating className={"inline-flex items-center gap-1 self-center "
              + "text-caption text-muted-foreground"}>
              <LoaderCircle className="size-3 motion-safe:animate-spin" aria-hidden />
              {t("ui.wait.updating")}
            </span>
          )}
        </div>
        {(actions || more || enlarge) && (
          <span className={"ml-auto flex min-w-0 flex-wrap items-center justify-end gap-x-3 "
            + "gap-y-1"}>
            {actions}
            {more && <MoreLink {...more} />}
            {enlarge && (
              <IconButton data-card-zoom label={t("ui.card.zoom")} aria-describedby={heading}
                onClick={enlarge} className="-my-1.5 -mr-2">
                <Maximize2 className="size-3.5" />
              </IconButton>
            )}
          </span>
        )}
      </header>
      <div ref={body} className={cn("flex min-w-0 flex-1 flex-col",
        scroll && "min-h-0 overflow-auto [scrollbar-width:thin]", bodyClassName)}>
        {children}
      </div>
      {zoom && (
        <LargeView open={large} onOpenChange={setLarge} title={title}>
          {zoom === true ? children : zoom}
        </LargeView>
      )}
    </section>
  );
}
