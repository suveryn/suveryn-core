/**
 * A workbook a reviewer sent back (suveryn-tracker#148): which rows are taken, as they are or in the reviewer's words,
 * and which are not, with why (the founder's choices of 13 December 2026: a row that can't be taken as it is, is
 * skipped and listed; one whose English changed since the export takes nothing and is asked again). It decides on
 * cells and on today's rows; `apply` then makes the files' new texts. Nothing is written here.
 */
import JSZip from "jszip";
import { LANGS, LOCALES, type Lang } from "../i18n/languages";
import { copyProblems } from "../i18n/rules";
import { edit, spotsIn } from "./edit";
import { rebuild, tokensOf, valueNames, type Notation } from "./rebuild";
import type { Entry } from "./sources";
import { RECORD, WORDS, type Row } from "./workbook";

type Value = string | number | boolean | Date | null | undefined;
/** The sheets as read-excel-file gives them. */
export type Sheets = { sheet: string; data: Value[][] }[];
/** A row that is taken: the wording it gets, or none when the reviewer found it right. */
export type Taken = { row: Row; wording?: string };
export type Refused = { id: string; where: string; wording: string; why: string };
export type Comment = { id: string; where: string; comment: string };
export type Returned = {
  lang: Lang; by: string; date: string; taken: Taken[]; refused: Refused[]; comments: Comment[]; unread: number;
  /** Today's sentences the workbook doesn't have: rows that were deleted, or sentences made since the export. */
  absent: { id: string; where: string }[];
};

/** The cells of an .xlsx that hold an Excel error ("#NAME?", a wording that starts with "="): "sheet4 F5". The reader
 *  gives them as empty, so a wording would be lost without a word. */
export async function errorCells(workbook: Uint8Array): Promise<string[]> {
  const sheets = (await JSZip.loadAsync(workbook)).file(/^xl\/worksheets\/[^/]+\.xml$/);
  const found = await Promise.all(sheets.map(async (f) => [...(await f.async("string")).matchAll(/<(?:\w+:)?c\b[^>]*>/g)]
    .filter(([cell]) => /\bt="e"/.test(cell)).map(([cell]) => `${f.name.replace(/^.*\/|\.xml$/g, "")} ${/\br="([A-Z]+\d+)"/.exec(cell)?.[1] ?? "?"}`)));
  return found.flat();
}

/** A cell as text: line ends as "\n", without the spaces around it. */
const said = (v: Value): string => (v === null || v === undefined ? "" : String(v)).replace(/_x000D_/g, "").replace(/\r\n?/g, "\n").trim();

/** A date cell, or one typed as text (day first, as the three languages write it), as 2027-01-15. */
export function dayOf(value: Value): string | undefined {
  const at = (y: number, m: number, d: number) => {
    const day = new Date(Date.UTC(y, m - 1, d));
    return day.getUTCMonth() === m - 1 && day.getUTCDate() === d ? day.toISOString().slice(0, 10) : undefined;
  };
  if (value instanceof Date) return Number.isNaN(value.getTime()) ? undefined : value.toISOString().slice(0, 10);
  const iso = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(said(value));
  if (iso) return at(Number(iso[1]), Number(iso[2]), Number(iso[3]));
  const typed = /^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})$/.exec(said(value));
  return typed ? at(Number(typed[3]), Number(typed[2]), Number(typed[1])) : undefined;
}

/** Why a wording can't stand in for a row's sentence; undefined when it can. */
function problem(row: Row, wording: string, lang: Lang): string | undefined {
  if (/[{}]/.test(wording)) return "it has { or } in it";
  const names = valueNames(row.entry);
  const now = row.current || row.source;
  const count = (list: string[], name: string) => list.filter((n) => n === name).length;
  const had = tokensOf(now, names), has = tokensOf(wording, names);
  // a sentence for one exact number may name it in words ("one page"), or in figures where it didn't
  const exact = new Set(row.choices.filter((c) => c.plural && c.key.startsWith("=")).map((c) => c.name));
  const missing = [...new Set(had)].filter((n) => count(has, n) < count(had, n) && !exact.has(n));
  if (missing.length) return `it leaves out ${missing.map((n) => `[${n}]`).join(", ")}`;
  const counted = new Set(row.choices.filter((c) => c.plural).map((c) => c.name));
  const added = [...new Set(has)].filter((n) => count(has, n) > count(had, n) && !(counted.has(n) && count(had, n) === 0 && count(has, n) === 1));
  if (added.length) return `it adds ${added.map((n) => `[${n}]`).join(", ")}`;
  const unknown = [...wording.matchAll(/\[[^\]]*\]/g)].map((m) => m[0]).filter((t) => !names.has(t.slice(1, -1)) && !now.includes(t) && !row.source.includes(t));
  if (unknown.length) return `${unknown.join(", ")} is no value of this sentence`;
  const marks = (t: string) => (t.match(/<\/?\w[^>]*>/g) ?? []).sort().join();
  if (marks(wording) !== marks(now)) return "its <…> marks differ from the sentence's";
  if (wording.includes("\n") && !now.includes("\n")) return "it holds a line break";
  if (row.max !== null && [...wording].length > row.max) return `it is ${[...wording].length} characters long, ${row.max} fit`;
  // only what the wording adds: a name a rule doesn't know (a partition's) is in the sentence already
  const already = copyProblems(lang, [[row.id, now]]).map(([, why]) => why);
  const broken = copyProblems(lang, [[row.id, wording]]).map(([, why]) => why).filter((why) => !already.includes(why));
  return broken.length ? `a house rule: ${broken.join(", ")}` : undefined;
}

/** The language a workbook reviews, by its guide's name. */
export const langOf = (sheets: Sheets): Lang | undefined => LANGS.find((l) => sheets[0]?.sheet === WORDS[l].tabs.guide);

/** What a returned workbook says about today's rows. Throws when it isn't one, or doesn't say who read it and when. */
export function readReturned(sheets: Sheets, lang: Lang, rows: Row[]): Returned {
  const w = WORDS[lang];
  const cell = (ref: string) => sheets[0].data[Number(ref.slice(1)) - 1]?.[ref.charCodeAt(0) - 65];
  const by = said(cell(RECORD.role)), date = dayOf(cell(RECORD.date));
  if (!by) throw new Error(`the first tab doesn't say who read it (a role and a place, cell ${RECORD.role})`);
  if (by.includes("@")) throw new Error(`cell ${RECORD.role} holds an address: the record is public, and takes a role and a place only`);
  if (!date) throw new Error(`the first tab has no date it was read (cell ${RECORD.date})`);
  const today = new Map(rows.map((r) => [r.id, r]));
  const out: Returned = { lang, by, date, taken: [], refused: [], comments: [], unread: 0, absent: [] };
  const met = new Map<string, number>();
  const lines = sheets.slice(1).flatMap(({ sheet, data }) => {
    const header = (data[0] ?? []).map(said);
    const at = (name: string, needed = true) => {
      const i = header.indexOf(name);
      if (i < 0 && needed) throw new Error(`the tab "${sheet}" has no column "${name}"`);
      return i;
    };
    const c = { id: at(w.columns.id), where: at(w.columns.where), source: at(w.columns.source), current: at(w.columns.current, lang !== "en"),
                ok: at(w.columns.ok), wording: at(w.columns.proposal), comment: at(w.columns.comment) };
    return data.slice(1).filter((line) => line.some((v) => said(v))).map((line) => ({
      id: said(line[c.id]), where: said(line[c.where]), source: said(line[c.source]), ok: said(line[c.ok]), wording: said(line[c.wording]),
      comment: said(line[c.comment]), isText: typeof (line[c.wording] ?? "") === "string", current: said(line[c.current < 0 ? c.source : c.current]),
    }));
  });
  if (!lines.length) throw new Error("it has no sentences");
  for (const l of lines) met.set(l.id, (met.get(l.id) ?? 0) + 1);
  out.absent = rows.filter((r) => !met.has(r.id)).map((r) => ({ id: r.id, where: r.where }));

  for (const l of lines) {
    const row = today.get(l.id);
    if (l.comment) out.comments.push({ id: l.id, where: l.where, comment: l.comment });
    if (!l.ok && !l.wording) {
      out.unread++;
      continue;
    }
    const refuse = (why: string) => out.refused.push({ id: l.id, where: l.where, wording: l.wording, why });
    const isYes = (text: string) => w.agreed.includes(text.toLowerCase().replaceAll("’", "'"));
    const agreed = isYes(l.ok);
    if (!l.id) refuse("its ID is gone");
    else if ((met.get(l.id) ?? 0) > 1) refuse("its ID is there more than once");
    else if (!row) refuse("this sentence no longer exists");
    else if (l.source !== said(row.source)) refuse("the English has changed since the export: to be asked again");
    else if (!l.isText) refuse("Excel made a date, a number or a yes/no of the wording: to be typed again as text");
    // it stands there already: taken in before, or made alike in the meantime
    else if (l.wording && !l.ok && l.wording === said(row.current)) out.taken.push({ row });
    else if (l.current !== said(row.current)) refuse("the wording has changed since the export: to be asked again");
    else if (l.ok && !agreed) refuse(`"${l.ok}" in the OK column is no clear yes`);
    else if (!l.wording || l.wording === said(row.current)) {
      if (row.current) out.taken.push({ row });
      else refuse("there is no wording yet to agree with");
    } else if (agreed) refuse("it has both an OK and another wording");
    else if (isYes(l.wording)) refuse(`"${l.wording}" stands in the column for another wording: an OK in the wrong place?`);
    else {
      const why = problem(row, l.wording, lang);
      if (why) refuse(why);
      // the spaces a sentence has around it are its place's, not the reviewer's
      else out.taken.push({ row, wording: /^\s*/.exec(row.current)![0] + l.wording + /\s*$/.exec(row.current)![0] });
    }
  }
  return out;
}

/** The notation a file holds an entry's sentence in. */
function notationOf(e: Entry, source: string): Notation {
  if (e.file.endsWith(".ts")) return spotsIn(source)(e.path)?.message ? "icu" : "plain";
  if (e.file.endsWith(".properties")) return e.i18next ? "i18next" : "java";
  return e.file.endsWith(".json") ? "braces" : "plain";
}

/**
 * The new text of every file the taken wordings change, by file ("core:packages/…"). A sentence that can't be written
 * back moves from `taken` to `refused`, all of its rows with a new wording. `fileText` gives a file's text of today.
 */
export function apply(back: Returned, rows: Row[], fileText: (file: string) => string): Map<string, string> {
  const files = new Map<string, string>();
  const locale = LOCALES[back.lang];
  const words = new Map(back.taken.filter((t) => t.wording !== undefined).map((t) => [t.row.id, t.wording!]));
  const byEntry = new Map<Entry, Row[]>();
  for (const row of rows) byEntry.set(row.entry, [...(byEntry.get(row.entry) ?? []), row]);
  for (const [e, own] of byEntry) {
    if (!own.some((r) => words.has(r.id))) continue;
    const source = files.get(e.file) ?? fileText(e.file);
    // the installer's and the account console's plurals are keys of their own: a row there is a whole sentence
    const choices = (r: Row) => (e.form || e.i18next ? [] : r.choices);
    const made = rebuild(e, notationOf(e, source), own.map((r) => ({ choices: choices(r), text: words.get(r.id) ?? r.current, reworded: words.has(r.id) })), locale);
    const edited = "refused" in made ? made : edit(e.file, source, e.path, made.text);
    if ("text" in edited) {
      files.set(e.file, edited.text);
      continue;
    }
    for (const r of own.filter((r) => words.has(r.id))) {
      back.refused.push({ id: r.id, where: r.where, wording: words.get(r.id)!, why: edited.refused });
      back.taken = back.taken.filter((t) => t.row !== r);
    }
  }
  return files;
}

/** What wasn't taken and what the reviewer remarked, as a list to go through with them. */
export function reportOf(back: Returned): string {
  const line = (r: { id: string; where: string }, text: string) => `- **${r.where}**: ${text}\n  \`${r.id}\``;
  const reworded = back.taken.filter((t) => t.wording !== undefined).length;
  return [
    `# Review in ${back.lang}, ${back.by}, ${back.date}`, "",
    `- Read and right: ${back.taken.length - reworded}`, `- Taken in the reviewer's words: ${reworded}`,
    `- Not taken: ${back.refused.length}`, `- Not read: ${back.unread}`,
    `- Not in the workbook: ${back.absent.length}`, "",
    ...(back.refused.length ? ["## Not taken", "", ...back.refused.map((r) => line(r, `${r.why}.${r.wording ? ` Their wording: "${r.wording}"` : ""}`)), ""] : []),
    ...(back.comments.length ? ["## Comments", "", ...back.comments.map((c) => line(c, c.comment)), ""] : []),
    ...(back.absent.length ? ["## Not in the workbook", "", "Rows that were deleted, or sentences made since the export.", "",
                             ...back.absent.map((r) => `- ${r.where}\n  \`${r.id}\``), ""] : []),
  ].join("\n");
}
