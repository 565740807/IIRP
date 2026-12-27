import type { ComponentType } from "react";
import type { CalendarDetail } from "./calendarEvents";

/**
 * An optional feature's view of a calendar event's windows, shown in the event panel in place of
 * the median path and the one window's daily candles. ``symbol`` is the code the window table
 * shows; ``picked`` the window last chosen in that table (null until one is), with a number that
 * changes on every choice, so choosing the same window again is a new choice.
 */
export type CalendarPick = { label: string; seq: number };
export type CalendarSlotProps = { detail: CalendarDetail; symbol: string; picked: CalendarPick | null };
export type CalendarExtension = ComponentType<CalendarSlotProps>;
