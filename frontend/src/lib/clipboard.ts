/** Copies text: the clipboard API where the page is allowed it (https or localhost), else a
 * selected text area (a plain http address on the local network). The text area goes beside
 * the button (``place``), inside the dialog, whose focus trap would refuse one in the body. */
export async function copyText(text: string, place: HTMLElement) {
  if (window.isSecureContext && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch { /* fall through to the text area */ }
  }
  const back = document.activeElement as HTMLElement | null;
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.opacity = "0";
  place.appendChild(area);
  area.focus();
  area.select();
  const copied = document.execCommand("copy");
  area.remove();
  back?.focus();
  return copied;
}
