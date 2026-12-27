import { useRef, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import {
  closestCenter, DndContext, KeyboardSensor, PointerSensor, useSensor, useSensors,
  type Announcements, type Modifier, type UniqueIdentifier,
} from "@dnd-kit/core";
import {
  arrayMove, SortableContext, sortableKeyboardCoordinates, useSortable,
  verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { GripVertical } from "lucide-react";
import type { BoardItem } from "@/lib/watchlist";
import { cn } from "@/lib/utils";
import { IconButton } from "@/components/ui/icon-button";

// Rows move up and down only.
const vertical: Modifier = ({ transform }) => ({ ...transform, x: 0 });

/**
 * One row that can be moved: the drag handle is its own button beside the row's link,
 * so the whole row still opens the stock and the handle never sits inside the link.
 */
function SortableRow({ ticker, children }: { ticker: string; children: ReactNode }) {
  const { t } = useTranslation();
  const {
    attributes, listeners, setNodeRef, setActivatorNodeRef, transform, transition, isDragging,
  } = useSortable({ id: ticker });
  return (
    <li ref={setNodeRef} style={{ transform: CSS.Translate.toString(transform), transition }}
      data-dragging={isDragging || undefined}
      className={cn("group relative", isDragging && "z-10 rounded-lg bg-popover shadow-md")}>
      {/* A 24px-wide target over the row's left padding, shown while the row is pointed at or
          focused; for fingers, a larger one while the list is being edited. */}
      <IconButton ref={setActivatorNodeRef} {...attributes} {...listeners}
        label={t("ui.watchlist.rail.drag.handle", { ticker })} data-watch-handle={ticker}
        className={cn("absolute top-1/2 -left-1.5 z-10 h-9 w-6 -translate-y-1/2 cursor-grab touch-none opacity-0",
          "group-focus-within:opacity-100 group-hover:opacity-100 focus-visible:opacity-100",
          "touch-input:hidden touch-input:h-control touch-input:w-control touch-input:bg-rail touch-input:opacity-100",
          "touch-input:group-data-editing/rail:inline-grid",
          isDragging && "cursor-grabbing text-foreground opacity-100")}>
        <GripVertical className="size-3.5" aria-hidden />
      </IconButton>
      {children}
    </li>
  );
}

/**
 * The panel's rows in the reader's order, moved by dragging a handle with the mouse or,
 * from a focused handle, with Space to pick up, the arrow keys to move, Space to drop and
 * Escape to cancel; every step is read out. ``move`` gets the whole new order.
 */
export function SortableRows({ items, label, row, move }: {
  items: readonly BoardItem[];
  label: string;
  row: (item: BoardItem) => ReactNode;
  move: (tickers: string[]) => void;
}) {
  const { t } = useTranslation();
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 4 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );
  const tickers = items.map((item) => item.ticker);
  const at = (id: UniqueIdentifier) => ({
    ticker: String(id), position: tickers.indexOf(String(id)) + 1, total: tickers.length,
  });
  // Whether the row being moved has left its place yet: until it has, being over its own
  // place says nothing, so "picked up" is not replaced at once by "at position n".
  const moved = useRef(false);
  const announcements: Announcements = {
    onDragStart: ({ active }) => {
      moved.current = false;
      return t("ui.watchlist.rail.drag.start", at(active.id));
    },
    onDragOver: ({ active, over }) => {
      if (!over || (over.id === active.id && !moved.current)) return undefined;
      moved.current = true;
      return t("ui.watchlist.rail.drag.over", { ...at(over.id), ticker: String(active.id) });
    },
    onDragEnd: ({ active, over }) => over
      ? t("ui.watchlist.rail.drag.end", { ...at(over.id), ticker: String(active.id) }) : undefined,
    onDragCancel: ({ active }) => t("ui.watchlist.rail.drag.cancel", at(active.id)),
  };
  return (
    <DndContext sensors={sensors} collisionDetection={closestCenter} modifiers={[vertical]}
      accessibility={{ announcements,
        screenReaderInstructions: { draggable: t("ui.watchlist.rail.drag.instructions") } }}
      onDragEnd={({ active, over }) => {
        if (!over || active.id === over.id) return;
        const from = tickers.indexOf(String(active.id));
        move(arrayMove(tickers, from, tickers.indexOf(String(over.id))));
      }}>
      <SortableContext items={tickers} strategy={verticalListSortingStrategy}>
        <ul aria-label={label}>
          {items.map((item) => (
            <SortableRow key={item.ticker} ticker={item.ticker}>{row(item)}</SortableRow>
          ))}
        </ul>
      </SortableContext>
    </DndContext>
  );
}
