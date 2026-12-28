#!/usr/bin/env node
/**
 * A reviewed workbook back into the files (suveryn-tracker#148): what the reviewer found right is recorded, what they
 * worded themselves goes where the sentence lives, in core, suveryn-appliance and suveryn-packs beside each other.
 * Deciding is src/translations/returned.ts, putting a message together rebuild.ts, changing a file edit.ts, the record
 * record.ts, all tested there.
 *
 *   npm run translations:import -- <workbook.xlsx> --appliance ../../../suveryn-appliance --packs ../../../suveryn-packs
 *                                  [--keycloak <unpacked Keycloak>] [--write]
 *
 * Without --write it only says what it would do. Either way it leaves a list beside the workbook of the rows it didn't
 * take and the reviewer's comments (<workbook>.md; it can hold the private packs' text). With --write it changes the
 * files, reads everything again and puts all of them back when a sentence doesn't read as it should; then it runs the
 * chat UI's tests of its texts, and names those of the other repositories. It commits nothing.
 */
import { spawnSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { parseArgs } from "node:util";
import readExcelFile from "read-excel-file/node";
import { FOLDER_OPTIONS, foldersOf, outside, rowsNow, stop, UI, withModules } from "./translations.mjs";

const { values: args, positionals } = parseArgs({ allowPositionals: true, options: { ...FOLDER_OPTIONS, write: { type: "boolean", default: false } } });
if (positionals.length !== 1 || !existsSync(positionals[0])) stop("Give one workbook: npm run translations:import -- <workbook.xlsx> --appliance … --packs …");
const workbook = resolve(positionals[0]);
const folders = foldersOf(args);
outside(dirname(workbook), folders, "A workbook and the list beside it");
const sheets = await readExcelFile(workbook, { trim: false }).catch((e) => stop(`${workbook}: not a workbook that can be read (${e.message})`));

/** Where a file of the review stands on disk: "core:packages/…". */
const onDisk = (file) => join(folders[file.slice(0, file.indexOf(":"))], file.slice(file.indexOf(":") + 1));

const { back, files, rows } = await withModules(async (load) => {
  const { errorCells, langOf, readReturned, apply, reportOf } = await load("/src/translations/returned.ts");
  const { recorded, recordPath, repoOf, REPOS } = await load("/src/translations/record.ts");
  const errors = await errorCells(readFileSync(workbook));
  if (errors.length) stop(`${workbook}: cells with an Excel error, to be typed again as text: ${errors.join(", ")}`);
  const lang = langOf(sheets);
  if (!lang) stop(`${workbook}: not a review workbook (its first tab isn't the guide)`);
  const { rows } = await rowsNow(load, folders, lang).catch((e) => stop(`${lang}: ${e.message}`));
  try {
    const back = readReturned(sheets, lang, rows);
    const text = (file) => (existsSync(onDisk(file)) ? readFileSync(onDisk(file), "utf8") : "");
    const files = apply(back, rows, text);
    for (const repo of REPOS) {
      const read = back.taken.filter((t) => repoOf(t.row.id)[0] === repo).map((t) => ({ ...t.row, current: t.wording ?? t.row.current,
        ...(lang === "en" ? { source: t.wording ?? t.row.source } : {}) }));
      const file = `${repo}:${recordPath(lang)}`;
      if (read.length) files.set(file, recorded(existsSync(onDisk(file)) ? text(file) : undefined, back.by, back.date, read));
    }
    const list = workbook.replace(/\.xlsx$/i, "") + ".md";
    writeFileSync(list, reportOf(back));
    const reworded = back.taken.filter((t) => t.wording !== undefined).length;
    console.log(`${lang}, read by "${back.by}" on ${back.date} (this goes into the repositories: a role and a place, never a name)`);
    console.log(`  right as they are: ${back.taken.length - reworded}\n  in the reviewer's words: ${reworded}\n  not taken: ${back.refused.length}` +
      `\n  not read: ${back.unread}\n  not in the workbook: ${back.absent.length}\n  comments: ${back.comments.length}\n  the list: ${list}`);
    return { back, files, rows };
  } catch (e) {
    return stop(`${workbook}: ${e.message}`);
  }
});

if (!args.write) {
  console.log(`Nothing written. With --write these change:\n${[...files.keys()].map((f) => `  ${f}`).join("\n") || "  none"}`);
  process.exit(0);
}

const before = new Map([...files.keys()].map((file) => [file, existsSync(onDisk(file)) ? readFileSync(onDisk(file), "utf8") : null]));
/** Every file as it was, one by one: what can't be put back is named, and doesn't stop the others. */
const putBack = () => [...before].flatMap(([file, text]) => {
  try {
    if (text !== null) writeFileSync(onDisk(file), text);
    else if (existsSync(onDisk(file))) rmSync(onDisk(file));
    return [];
  } catch (e) {
    return [`${file}: ${e.message}`];
  }
});
let wrong;
try {
  for (const [file, text] of files) {
    mkdirSync(dirname(onDisk(file)), { recursive: true });
    writeFileSync(onDisk(file), text);
  }
  // read again from disk: every sentence reads as it should, the reviewer's and all the others
  const words = new Map(back.taken.filter((t) => t.wording !== undefined).map((t) => [t.row.id, t.wording]));
  const again = await withModules((load) => rowsNow(load, folders, back.lang));
  const now = new Map(again.rows.map((r) => [r.id, r.current]));
  wrong = rows.filter((r) => now.get(r.id) !== (words.get(r.id) ?? r.current)).map((r) => r.id);
} catch (e) {
  wrong = [`writing or reading again failed: ${e.message}`];
}
if (wrong.length) {
  const left = putBack();
  stop(`${left.length ? `NOT put back, undo these with git:\n  ${left.join("\n  ")}\nThe rest is` : "Everything is"} put back. What went wrong ` +
    `(a sentence's ID: it doesn't read as it should):\n  ${wrong.join("\n  ")}`);
}
console.log(`Written:\n${[...files.keys()].map((f) => `  ${f}`).join("\n") || "  nothing"}`);

const tests = spawnSync("npx", ["vitest", "run", "src/i18n", "src/setup", "src/translations"], { cwd: UI, stdio: "inherit" });
const touched = (repo) => [...files.keys()].some((f) => f.startsWith(repo));
if (touched("core:packages/playbooks") || touched("core:packages/api-gateway")) console.log("Run too, in core: uv run pytest packages/playbooks/tests packages/harness/tests packages/api-gateway/tests");
if (touched("appliance:")) console.log("Run too, in suveryn-appliance: python3 -m pytest keycloak image/mkosi/test");
if (touched("packs:")) console.log("Run too, for suveryn-packs: its CI loads every pack with core's loader");
if (tests.status !== 0) stop("The files are changed, but a test of the texts fails (above): correct the sentence, or undo with git.");
