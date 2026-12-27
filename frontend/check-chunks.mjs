// Fails the build when a JavaScript chunk passes the size limit after minification, so a
// large chunk is split (or loaded on demand) instead of the limit being raised, and when any
// file holds the component catalog (src/catalog), which is for development only.
//   node check-chunks.mjs [directory]   (default: dist/assets)
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

/** Vite's warning limit, in bytes (Vite counts a kilobyte as 1000 bytes). */
export const LIMIT = 500_000;

/** The JavaScript files in a directory larger than the limit, largest first. */
export function oversized(directory, limit = LIMIT) {
  return fs.readdirSync(directory)
    .filter((name) => name.endsWith(".js"))
    .map((name) => ({ name, bytes: fs.statSync(path.join(directory, name)).size }))
    .filter((file) => file.bytes > limit)
    .sort((a, b) => b.bytes - a.bytes);
}

/** The files of a build (its directories included) that hold a part of the component catalog. */
export function catalogParts(directory) {
  return fs.readdirSync(directory, { recursive: true })
    .filter((name) => /\.(js|css|html|json)$/.test(name))
    .filter((name) => /data-catalog|src\/catalog\//.test(fs.readFileSync(path.join(directory, name), "utf8")));
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const directory = process.argv[2] ?? fileURLToPath(new URL("dist/assets", import.meta.url));
  const found = oversized(directory);
  for (const file of found) {
    console.error(`${file.name}: ${(file.bytes / 1000).toFixed(2)} kB, over the ${LIMIT / 1000} kB limit`);
  }
  const catalog = catalogParts(directory);
  if (catalog.length) {
    console.error(`${catalog.join(", ")}: holds the component catalog; import nothing from src/catalog`);
    process.exit(1);
  }
  if (found.length) {
    console.error("Split the chunk in vite.config.ts (manualChunks) or import less; do not raise the limit.");
    process.exit(1);
  }
  console.log(`chunks: every JavaScript chunk is within ${LIMIT / 1000} kB; no component catalog`);
}
