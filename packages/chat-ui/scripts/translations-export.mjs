#!/usr/bin/env node
/**
 * The review workbooks (suveryn-tracker#148): one .xlsx per language with every sentence of sūveryn and Keycloak's
 * words on its pages, for a native speaker to read before a pilot (#121). Reading is src/translations/read.ts and the
 * rows and tabs src/translations/workbook.ts, both tested there; this says what it read and writes the workbooks.
 *
 *   npm run translations:export -- --appliance ../../../suveryn-appliance --packs ../../../suveryn-packs
 *                                  --out <folder> [--keycloak <unpacked Keycloak>] [--lang en,nl,fr]
 *
 * The folders: scripts/translations.mjs. A part that reads nothing stops it. Writes suveryn-texts-<lang>-<date>.xlsx,
 * into a folder outside the checkouts (they hold the private packs' text), and changes none of the checkouts.
 */
import { mkdirSync } from "node:fs";
import { join, resolve } from "node:path";
import { parseArgs } from "node:util";
import writeExcelFile from "write-excel-file/node";
import { FOLDER_OPTIONS, foldersOf, outside, rowsNow, stop, withModules } from "./translations.mjs";

const { values: args } = parseArgs({ options: {
  ...FOLDER_OPTIONS, out: { type: "string" }, lang: { type: "string", default: "en,nl,fr" },
} });
const folders = foldersOf(args);
if (!args.out) stop("--out: a folder outside the checkouts is needed");
outside(resolve(args.out), folders, "A workbook");

await withModules(async (load) => {
  const { LANGS, LOCALES } = await load("/src/i18n/languages.ts");
  const chosen = args.lang.split(",").map((l) => l.trim()).filter(Boolean);
  const unknown = chosen.filter((l) => !LANGS.includes(l));
  if (unknown.length) stop(`--lang: sūveryn has ${LANGS.join(", ")}, not ${unknown.join(", ")}`);
  const { sheetsOf } = await load("/src/translations/workbook.ts");
  const { date } = await load("/src/i18n/format.ts");
  const now = new Date();
  mkdirSync(resolve(args.out), { recursive: true });

  for (const lang of chosen) {
    const { rows, parts } = await rowsNow(load, folders, lang).catch((e) => stop(`${lang}: ${e.message}`));
    const file = join(resolve(args.out), `suveryn-texts-${lang}-${now.toISOString().slice(0, 10)}.xlsx`);
    await writeExcelFile(sheetsOf(rows, lang, date(now, LOCALES[lang]))).toFile(file);
    console.log(`${file}: ${rows.length} rows`);
    for (const [part, n] of parts) console.log(`  ${part}: ${n} sentences`);
  }
});
