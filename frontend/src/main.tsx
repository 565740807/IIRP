import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { MutationCache, notifyManager, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { App } from "./App";
import { initColors } from "./lib/colors";
import { initFont } from "./lib/font";
import { initTheme } from "./lib/theme";
import { retryQuery, retryQueryDelay } from "./lib/busy";
import { initialize } from "./i18n";
import { featureLocales } from "./feature-locales";
import { listenForStaleChunks } from "./lib/staleBundle";
import { loadAccess, sandboxSaved } from "./lib/access";
import { pageNamespaces, preloadPage } from "./lib/parts";
import { RecoveryBoundary } from "./components/ui/recovery";
import "./app.css";

// Before the first chunk is requested: code from before an update reloads once.
listenForStaleChunks();
// The guest entry's shell differs from the owner's: known before the first render, read
// alongside the translations.
const shell = Promise.all([initialize(featureLocales, pageNamespaces(window.location)), loadAccess()]);
// The page's own code, loaded at the same time: with it the first render draws the page and its
// reads start (lib/parts). A slow one does not hold the shell back for more than this.
const PAGE_WAIT_MS = 150;
// Its font comes along too: text drawn before it takes other widths and moves when it comes.
const font = document.fonts.load('1em "Inter Variable"').catch(() => undefined);
const page = Promise.all([preloadPage(window.location), font]);
const ready = shell.then(() => Promise.race([page,
  new Promise((resolve) => window.setTimeout(resolve, PAGE_WAIT_MS))]));
// The theme, font and colors cached from the last visit, before anything is painted.
initTheme();
initFont();
initColors();

// A write that starts is on screen before the next click is heard: by default its pending state waits
// for a timer, and in that moment a double click on a button not yet disabled sends it twice.
notifyManager.setScheduler(queueMicrotask);

const client: QueryClient = new QueryClient({
  // Any action may start or change a task: the task entry and the Data page's task table
  // read their lists at once instead of waiting for their slow idle poll. Only mounted
  // lists read again, and nothing else invalidates them after an action: a second
  // invalidation would restart the read in flight. A guest's save may open or find
  // cleared their saved data, whose end the top bar shows.
  mutationCache: new MutationCache({
    onSettled: () => {
      void client.invalidateQueries({ queryKey: ["my-tasks"] });
      void client.invalidateQueries({ queryKey: ["batches"] });
      sandboxSaved(client);
    },
  }),
  defaultOptions: {
    queries: { retry: retryQuery, retryDelay: retryQueryDelay, staleTime: 5_000, refetchOnWindowFocus: true },
  },
});
const root = ReactDOM.createRoot(document.getElementById("root")!);
// Initial translations load before the application renders. Keep a neutral
// skeleton visible while the selected resource chunk travels over the network.
root.render(<div className="space-y-4 p-6" aria-busy="true">
  <div className="skeleton h-10 max-w-md rounded-lg" />
  <div className="skeleton h-72 rounded-lg" />
</div>);
void ready.then(() => root.render(
  <React.StrictMode>
    <QueryClientProvider client={client}>
      <BrowserRouter>
        <RecoveryBoundary className="m-6">
          <App />
        </RecoveryBoundary>
      </BrowserRouter>
    </QueryClientProvider>
  </React.StrictMode>,
));
