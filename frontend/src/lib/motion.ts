/**
 * How long things move, in milliseconds, by what moves. The same values as the --motion-* tokens
 * in index.css (tests/motion.test.mjs compares them), for motion and ECharts, which take numbers.
 * Styles use the tokens: `duration-pop ease-settle`.
 */
export const MOTION_MS = {
  /** Hover, press. */
  press: 100,
  /** A menu, a tip or a veil coming and going. */
  pop: 150,
  /** The content of a page or topic fading in. */
  page: 200,
  /** A drawer or side panel sliding in. */
  panel: 250,
  /** A new row dropping in from above. */
  arrive: 300,
} as const;
export type Move = keyof typeof MOTION_MS;

/** The one curve: quick to start, slow to settle. */
export const SETTLE = [0.2, 0.8, 0.2, 1] as const;

/**
 * The `transition` of a motion component. Reduced motion needs nothing here: MotionConfig around
 * the application drops the movement.
 */
export function moving(move: Move) {
  return { duration: MOTION_MS[move] / 1000, ease: [...SETTLE] as [number, number, number, number] };
}

/** The animation options of an ECharts chart; `still` (useReducedMotion) draws it at once. */
export function chartMotion(move: Move, still: boolean | null = false) {
  // ECharts reads a cubic-bezier() like CSS does, but its types list only the named curves.
  const easing = `cubic-bezier(${SETTLE.join(",")})` as "cubicOut";
  return {
    animation: !still,
    animationDuration: MOTION_MS[move], animationDurationUpdate: MOTION_MS[move],
    animationEasing: easing, animationEasingUpdate: easing,
  };
}
