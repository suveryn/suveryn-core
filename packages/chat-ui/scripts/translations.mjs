/**
 * What the review workbook's two commands share (suveryn-tracker#148; translations-export.mjs, translations-import.mjs):
 * their folders, and today's rows of a language. The reading itself is src/translations/read.ts.
 *
 *   --appliance <suveryn-appliance> --packs <suveryn-packs>   the checkouts beside core, both needed
 *   --keycloak <folder>   the Keycloak release the appliance pins, unpacked: by default where the appliance's
 *                         screenshots keep it (keycloak/theme/screenshots/.keycloak/keycloak-<version>)
 */
import { existsSync, readFileSync, realpathSync } from "node:fs";
import { basename, dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

export const UI = join(dirname(fileURLToPath(import.meta.url)), "..");
export const FOLDER_OPTIONS = { appliance: { type: "string" }, packs: { type: "string" }, keycloak: { type: "string" } };

export const stop = (why) => {
  console.error(why);
  process.exit(2);
};

/** The four folders everything is read from, checked. */
export function foldersOf(args) {
  const need = (name) => {
    const path = args[name] && resolve(args[name]);
    if (!path || !existsSync(path)) stop(`--${name}: the suveryn-${name} checkout beside core is needed (${path ?? "not given"})`);
    return path;
  };
  const appliance = need("appliance"), packs = need("packs");
  const pinned = JSON.parse(readFileSync(join(appliance, "provision", "versions.json"), "utf8")).keycloak.version;
  const keycloak = resolve(args.keycloak ?? join(appliance, "keycloak", "theme", "screenshots", ".keycloak", `keycloak-${pinned}`));
  if (!existsSync(keycloak)) stop(`--keycloak: Keycloak ${pinned}, unpacked, is needed (${keycloak} isn't there). In suveryn-appliance:\n` +
    `  python3 -c "import sys; sys.path.insert(0, 'keycloak'); from pathlib import Path; from distribution import unpacked; ` +
    `print(unpacked(Path('keycloak/theme/screenshots/.keycloak')))"`);
  return { core: join(UI, "..", ".."), appliance, packs, keycloak };
}

/** Stops when a folder is inside one of the checkouts: the workbooks and the lists hold the private packs' text. */
export function outside(folder, folders, what) {
  // where it really is: a link into a checkout is inside it, also for a folder that is still to be made
  const real = (path) => (existsSync(path) ? realpathSync(path) : join(real(dirname(path)), basename(path)));
  for (const checkout of [folders.core, folders.appliance, folders.packs]) {
    if (!relative(real(checkout), real(folder)).startsWith("..")) stop(`${what} can hold the private packs' text and may not stand in a checkout (${checkout}): give a folder outside it`);
  }
}

/** Runs `work` with a loader of the chat UI's modules as they are on disk now. */
export async function withModules(work) {
  const vite = await createServer({ root: UI, logLevel: "error", server: { middlewareMode: true }, appType: "custom" });
  try {
    return await work((path) => vite.ssrLoadModule(path));
  } finally {
    await vite.close();
  }
}

/** Today's rows of a language, with what was read before, and how many sentences each part gave. */
export async function rowsNow(load, folders, lang) {
  const { readAll } = await load("/src/translations/read.ts");
  const { rowsOf } = await load("/src/translations/workbook.ts");
  const { readMarks } = await load("/src/translations/record.ts");
  const table = async (path) => (await load(path)).default;
  const tables = {
    chat: { en: await table("/src/i18n/en.ts"), target: await table(`/src/i18n/${lang}.ts`), notes: (await load("/src/i18n/notes.ts")).notes },
    setup: { en: await table("/src/setup/i18n/en.ts"), target: await table(`/src/setup/i18n/${lang}.ts`), notes: (await load("/src/setup/i18n/notes.ts")).notes },
    backups: { en: (await load("/src/i18n/backups/en.ts")).backupMessages, target: (await load(`/src/i18n/backups/${lang}.ts`)).backupMessages },
  };
  const { entries, parts } = await readAll(folders, tables, lang);
  return { rows: rowsOf(entries, lang, readMarks(folders, lang)), parts };
}
