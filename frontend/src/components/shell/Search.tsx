import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Search as SearchIcon, X } from "lucide-react";
import { flushSync } from "react-dom";
import { client, unwrap } from "@/lib/api-client";
import { tm } from "@/i18n";
import { searchAnalysisHref, sourceContext } from "@/lib/navigation";
import { cn } from "@/lib/utils";
import { IconButton } from "@/components/ui/icon-button";
import { SEARCH_EXTENSIONS } from "@/features";
import { SearchExtensions, SearchAction, useSearchTools } from "@/lib/searchExtensions";

const TEXT_FIELDS = ["INPUT", "TEXTAREA", "SELECT"];
const KEY_HINT = "pointer-events-none absolute top-1/2 right-2 -translate-y-1/2 rounded border "
  + "bg-muted px-1.5 font-sans text-xs leading-4 text-muted-foreground";

/** Typing goes to this element, so a "/" pressed there is text, not the search shortcut. */
function typingInto(target: EventTarget | null) {
  if (!(target instanceof HTMLElement)) return false;
  if (target.isContentEditable || TEXT_FIELDS.includes(target.tagName)) return true;
  return !!target.closest("[role=dialog]");
}

/** Local search only: companies, people and securities already saved, also by their aliases (config/aliases.toml). */
export function Search() {

  const [input, setInput] = useState("");
  const [term, setTerm] = useState("");
  useEffect(() => {
    const timer = window.setTimeout(() => setTerm(input.trim()), 200);
    return () => window.clearTimeout(timer);
  }, [input]);
  return <SearchExtensions sources={SEARCH_EXTENSIONS} term={term}><SearchContent input={input} setInput={setInput} term={term} /></SearchExtensions>;
}
function SearchContent({ input, setInput, term }: { input: string; setInput: (value: string) => void; term: string }) {
  const { t } = useTranslation();
  const location = useLocation();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  // Where the bar has no room for the box, an icon opens it over the bar.
  const [over, setOver] = useState(false);
  const icon = useRef<HTMLButtonElement>(null);
  const reach = () => {
    flushSync(() => setOver(true));
    field.current?.focus();
  };
  const root = useRef<HTMLDivElement>(null);
  const field = useRef<HTMLInputElement>(null);
  // "/" anywhere outside a text field or dialog moves the cursor here.
  useEffect(() => {
    const focus = (event: KeyboardEvent) => {
      const modified = event.ctrlKey || event.metaKey || event.altKey;
      if (event.key !== "/" || modified || event.defaultPrevented) return;
      if (typingInto(event.target)) return;
      event.preventDefault();
      reach();
    };
    document.addEventListener("keydown", focus);
    return () => document.removeEventListener("keydown", focus);
  }, []);
  const tools = useSearchTools();
  const results = useQuery({
    queryKey: ["search", term],
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/search", { params: { query: { q: term } }, signal })),
    enabled: term.length > 0,
    staleTime: 30_000,
  });
  const items = [...(results.data?.items ?? []), ...tools.flatMap(tool => tool.items ?? [])];
  const pending = results.isPending || tools.some(tool => tool.pending);
  const error = results.error ?? tools.find(tool => tool.error)?.error;
  // Only a complete ticker backed by a local security gets a direct analysis action.
  const symbol = term.toUpperCase().replaceAll(".", "-");
  const ticker = results.data?.items.some(item => item.security_id
    && item.ticker?.toUpperCase().replaceAll(".", "-") === symbol);
  const options = [
    ...items.map((item) => ({ key: `${item.kind}-${item.id}`, href: item.href, item })),
    ...(ticker ? [{ key: "analysis", href: searchAnalysisHref(term), item: null }] : []),
  ];
  const close = () => {
    setOpen(false);
    setOver(false);
    setInput("");
  };
  /** Back to the icon that opened the box, with the focus. */
  const leave = () => {
    setOpen(false);
    field.current?.blur();
    icon.current?.focus();
  };
  const go = () => {
    navigate(options[Math.min(active, options.length - 1)].href, { state: sourceContext(location) });
    close();
  };
  // Enter pressed before the results of what is typed are in opens the first one once they are.
  const typed = input.trim();
  const settled = term === typed && !pending;
  const [entered, setEntered] = useState<string | null>(null);
  useEffect(() => {
    if (entered === null || !settled) return;
    setEntered(null);
    if (entered === typed && options.length) go();
  }, [entered, settled]); // eslint-disable-line react-hooks/exhaustive-deps
  return <>
    <IconButton ref={icon} label={t("ui.search.placeholder")} title={t("ui.search.open")} data-search-open
      onClick={reach} className="hidden compact:inline-grid"><SearchIcon /></IconButton>
    <div data-search-over={over || undefined} className={cn(!over && "compact:hidden", over && cn("compact:absolute",
      "compact:inset-0 compact:z-10 compact:flex compact:items-center compact:justify-center compact:bg-background compact:px-4"))}>
    <div ref={root} className={cn("relative w-(--search-w)", over && "compact:w-full compact:max-w-xl")}>
      <SearchIcon className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
      <input
        ref={field}
        role="combobox"
        aria-expanded={open && !!term}
        aria-controls="search-results"
        aria-activedescendant={open && term ? `search-option-${active}` : undefined}
        aria-label={t("ui.search.placeholder")}
        aria-keyshortcuts="/"
        placeholder={t("ui.search.hint")}
        value={input}
        onChange={(event) => {
          setInput(event.target.value);
          setActive(0);
          setEntered(null);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        onBlur={(event) => {
          setEntered(null);
          if (!root.current?.contains(event.relatedTarget)) {
            setOpen(false);
            setOver(false);
          }
        }}
        onKeyDown={(event) => {
          if (event.key === "Escape") {
            leave();
          }
          // An Enter that ends an input method's word is part of the typing.
          if (event.key === "Enter" && typed && !event.nativeEvent.isComposing) {
            event.preventDefault();
            if (!settled) setEntered(typed);
            else if (options.length) go();
          }
          if (!term || !options.length || !["ArrowDown", "ArrowUp"].includes(event.key)) return;
          event.preventDefault();
          setActive((index) => (index + (event.key === "ArrowDown" ? 1 : -1) + options.length) % options.length);
        }}
        className={cn("h-control w-full rounded-control border border-transparent bg-muted pr-8 pl-8 text-entry",
          "outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/30")}
      />
      {!input && (
        <kbd aria-hidden className={cn(KEY_HINT, "compact:hidden")}>
          /
        </kbd>
      )}
      {(input || over) && (
        // Over the bar an empty box is closed by it: a finger has no Esc.
        <button
          type="button"
          data-search-close={!input || undefined}
          aria-label={t(input ? "ui.search.clear" : "ui.close")}
          onMouseDown={(event) => event.preventDefault()}
          onClick={() => (input ? setInput("") : leave())}
          className={cn("absolute top-0 right-0 grid size-control place-items-center rounded-control text-muted-foreground hover:text-foreground",
            !input && "hidden compact:grid")}
        >
          <X className="size-3.5" />
        </button>
      )}
      {open && term && (
        <div
          id="search-results"
          role="listbox"
          aria-label={t("ui.search.results")}
          className="absolute top-[calc(100%+6px)] right-0 z-50 w-[max(100%,26rem)] max-w-[calc(100vw-2rem)] overflow-hidden rounded-lg border bg-popover p-1 shadow-lg"
        >
          <p className="px-2 py-1.5 text-xs text-muted-foreground" role="status">
            {pending
              ? t("ui.search.searching")
              : error
                ? error.message
                : items.length
                  ? t("ui.search.found", { count: items.length })
                  : t("ui.search.none")}
          </p>
          {options.map((option, index) => (
            <div key={option.key} className={cn("flex items-center gap-1 rounded-md pr-1", active === index && "bg-accent")}>
              <Link
                id={`search-option-${index}`}
                role="option"
                aria-selected={active === index}
                to={option.href}
                state={sourceContext(location)}
                onMouseDown={(event) => event.preventDefault()}
                onMouseEnter={() => setActive(index)}
                onClick={close}
                className="flex min-w-0 flex-1 items-baseline gap-2 px-2 py-1.5 text-sm touch-input:py-3"
              >
                {option.item ? (
                  <>
                    <span className="truncate font-medium">{option.item.name}</span>
                    {option.item.ticker && <span className="text-xs text-muted-foreground tabular-nums">{option.item.ticker}</span>}
                    {option.item.detail && <span className="truncate text-xs text-muted-foreground">{option.item.detail}</span>}
                    {option.item.alias && (
                      <span className="shrink-0 rounded bg-muted px-1.5 text-xs text-muted-foreground">{t("ui.search.alias", { alias: option.item.alias })}</span>
                    )}
                    <span className="ml-auto shrink-0 text-xs text-muted-foreground">{t(`ui.search.kind.${option.item.kind}`)}</span>
                  </>
                ) : (
                  <span className="text-muted-foreground">{t("ui.search.analysis", { ticker: term.toUpperCase() })}</span>
                )}
              </Link>
              {option.item && <SearchAction item={option.item} />}
            </div>
          ))}
          {results.data && <p className="px-2 pt-1 pb-1.5 text-xs text-muted-foreground">{tm(results.data.data.message)}</p>}
        </div>
      )}
    </div>
    </div>
  </>;
}
