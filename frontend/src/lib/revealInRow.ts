/**
 * Keeps the current one of a row's links (`aria-current="page"`) in view while the row is shorter
 * than they are, now and whenever its width or theirs changes: they widen once the page's font has
 * loaded. A list of them that scrolls up and down is kept likewise. Only the row scrolls;
 * scrollIntoView would move the page too.
 */
export function revealInRow(row: HTMLElement) {
  const spare = 24; // of the next one, so that it is clear there is more
  const reveal = () => {
    const link = row.querySelector<HTMLElement>('[aria-current="page"]');
    if (!link) return;
    const [at, box] = [link.getBoundingClientRect(), row.getBoundingClientRect()];
    if (row.scrollHeight > row.clientHeight) {
      row.scrollTop += Math.min(0, at.top - spare - box.top) + Math.max(0, at.bottom + spare - box.bottom);
    }
    if (row.scrollWidth <= row.clientWidth) return;
    const start = at.left - box.left + row.scrollLeft;
    const end = start + link.offsetWidth;
    if (start - spare < row.scrollLeft) row.scrollLeft = start - spare;
    else if (end + spare > row.scrollLeft + row.clientWidth) row.scrollLeft = end + spare - row.clientWidth;
  };
  reveal();
  const resized = new ResizeObserver(reveal);
  for (const element of [row, ...row.querySelectorAll("a")]) resized.observe(element);
  return () => resized.disconnect();
}
