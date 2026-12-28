/**
 * The review workbook for one language (suveryn-tracker#148): a guide with the reviewer's record, then a tab per part
 * of sūveryn in the order a pilot needs them (tabs.json), one row per sentence or per variant. Each row says where the
 * sentence is, the English, which variant, the current wording, an OK column and one for the reviewer's wording, a
 * comment, then the translator's note, the length limit, its status and its ID, by which the import (`returned.ts`)
 * takes it back. The English workbook has no "Now": the English is what is reviewed.
 *
 * This builds the rows and the sheets' contents; `read.ts` reads the files and `scripts/translations-export.mjs`
 * writes the .xlsx.
 */
import { whole } from "../i18n/format";
import { LOCALES, type Lang } from "../i18n/languages";
import { valueNotes } from "../i18n/notes";
import tabRules from "./tabs.json";
import en from "./words/en.json";
import fr from "./words/fr.json";
import nl from "./words/nl.json";
import { markOf } from "./record";
import type { Entry } from "./sources";
import { valuesOf, variants, type Choice, type Variant } from "./variants";

export const WORDS = { en, nl, fr };
export type Words = typeof nl;

/** One row of a tab. */
export type Row = {
  tab: string; where: string; note: string; source: string; variant: string; current: string; max: number | null;
  status: string; id: string;
  /** What the row was made from, for writing a wording back. */
  entry: Entry; choices: Choice[];
};

/** A key's or an option's characters that would read as part of the ID's own notation, percent-encoded. */
const escape = (s: string) => s.replace(/[%#?&\s]/g, (c) => encodeURIComponent(c));

/**
 * A row's ID: the file its sentence lives in, its key there as a JSON Pointer (RFC 6901: a segment's "~" is "~0" and
 * its "/" is "~1"), and for a variant its choices after "?", each "value=option" (an exact number's option keeps its
 * "=": "n==0"). "core:packages/chat-ui/src/i18n/nl.ts#/messages/answer.empty",
 * "core:packages/chat-ui/src/i18n/nl.ts#/pages?n=one".
 */
export function rowId(file: string, path: string[], choices: Choice[]): string {
  const pointer = path.map((p) => "/" + escape(p.replace(/~/g, "~0").replace(/\//g, "~1"))).join("");
  return `${file}#${pointer}` + (choices.length ? "?" + choices.map((c) => `${escape(c.name)}=${escape(c.key)}`).join("&") : "");
}

/** What a variant is, in the reviewed language's terms: "n = 1" for a plural option (each number it is shown for:
 *  "n = 2, 1 000 000"), "role: reader" for a choice. */
export function variantLabel(choices: Choice[], lang: Lang): string {
  return choices.map((c) => c.plural && c.numbers
    ? `${c.name} = ${c.numbers.map((n) => whole(n, LOCALES[lang])).join(", ")}` : `${c.name}: ${c.key}`).join(" · ");
}

/** An entry's note with what each of its values means (the chat's values: i18n/notes.ts), as "[why]: …". */
function noteWithValues(e: Entry): string {
  if (e.place !== "chat") return e.note;
  const values = valuesOf(e.source || e.target || "").filter((v) => v in valueNotes).map((v) => `[${v}]: ${valueNotes[v]}`);
  return [e.note, ...values].filter(Boolean).join(" ");
}

const I18NEXT_FORMS: Record<string, number> = { zero: 0, one: 1, two: 2, few: 3, many: 1000000, other: 2 };

/** i18next's text (the account console) as a reviewer reads it: one row, `{{name}}` as `[name]`, every other character
 *  as the screen shows it; a key ending in a plural form (`_one`, `_other`) is that variant of its sentence. */
function i18nextVariant(e: Entry): Variant {
  const show = (t: string) => t.replace(/\{\{\s*-?\s*([\w.]+)\s*\}\}/g, "[$1]");
  const form = /_(zero|one|two|few|many|other)$/.exec(e.path[e.path.length - 1])?.[1];
  return {
    choices: form ? [{ name: "count", key: form, plural: true, numbers: [I18NEXT_FORMS[form]] }] : [],
    source: show(e.source), target: show(e.target ?? ""),
  };
}

/** The rows of the entries, for reviewing them in `lang`; `read` says which were read before, and with which mark. */
export function rowsOf(entries: Entry[], lang: Lang, read: Map<string, string> = new Map()): Row[] {
  const w: Words = WORDS[lang];
  return entries.flatMap((e) => {
    const place = ((w.places as Record<string, string>)[e.place] ?? e.place) + (e.keycloak ? ` (${w.keycloak})` : "");
    const note = noteWithValues(e);
    // the installer's plural pair is two entries of its file: a row each, said as a variant, its ID the file's key
    const shown = e.i18next ? [i18nextVariant(e)] : variants(e.source, e.target, LOCALES[lang]).map((v) => e.form
      ? { ...v, choices: [{ name: "n", key: e.form === "one" ? "one" : "other", plural: true as const, numbers: [e.form === "one" ? 1 : 2] }] } : v);
    return shown.map((v) => {
      const id = rowId(e.file, e.path, e.form || e.i18next ? [] : v.choices);
      const mark = read.get(id);
      const status = mark !== undefined ? (mark === markOf({ source: v.source, current: v.target }) ? w.status.reviewed : w.status.changed)
        : e.source === "" ? w.status.onlyHere : !e.target ? w.status.notTranslated
        : v.target === v.source && lang !== "en" ? w.status.sameAsSource : w.status.notReviewed;
      return {
        tab: e.tab, where: `${place} · ${e.shown ?? e.path.join(".")}`, note, source: v.source, variant: variantLabel(v.choices, lang),
        current: v.target, max: e.max ?? null, status, id, entry: e, choices: v.choices,
      };
    });
  });
}

type Cell = { value?: string | number | null; type?: typeof String | typeof Number; fontWeight?: "bold"; wrap?: boolean; backgroundColor?: string };
type Sheet = { sheet: string; data: Cell[][]; columns: { width: number }[]; stickyRowsCount?: number };

/** Where the reviewer's record is on the guide sheet, for the import: their role and place, and the date. */
export const RECORD = { role: "B3", date: "B4" };

/** The workbook's sheets, as write-excel-file takes them: the guide first, then each tab that has rows. */
export function sheetsOf(rows: Row[], lang: Lang, day: string): Sheet[] {
  const w: Words = WORDS[lang];
  const c = w.columns;
  const english = lang === "en";
  // what a reviewer reads and writes first, from the left; what explains it after; the ID last
  const names = [c.where, c.source, c.variant, ...(english ? [] : [c.current]), c.ok, c.proposal, c.comment, c.note, c.max, c.status, c.id];
  const header: Cell[] = names.map((value) => ({ value, type: String, fontWeight: "bold", backgroundColor: "#EEEEEE" }));
  const text = (value: string): Cell => ({ value, type: String, wrap: true });
  const bold = (value: string): Cell => ({ value, type: String, fontWeight: "bold" });
  const fill: Cell = { value: null, backgroundColor: "#FFF6D5" };
  const guide: Sheet = {
    sheet: w.tabs.guide,
    data: [[bold(w.tabs.guide)], [bold(w.record.title)], [text(w.record.role), fill], [text(w.record.date), fill], [{ value: null }],
           ...w.guide.map((line) => [text(line.replace("{date}", day))])],
    columns: [{ width: 100 }, { width: 40 }],
  };
  const widths = [24, 44, 14, ...(english ? [] : [44]), 9, 44, 28, 40, 6, 18, 30];
  const tabs = tabRules.tabs.map((tab) => ({ tab, mine: rows.filter((r) => r.tab === tab) })).filter(({ mine }) => mine.length > 0)
    .map(({ tab, mine }): Sheet => ({
      sheet: (w.tabs as Record<string, string>)[tab],
      data: [header, ...mine.map((r): Cell[] => [
        text(r.where), text(r.source), text(r.variant), ...(english ? [] : [text(r.current)]), text(""), text(""), text(""), text(r.note),
        r.max === null ? { value: null } : { value: r.max, type: Number }, text(r.status), { value: r.id, type: String },
      ])],
      columns: widths.map((width) => ({ width })),
      stickyRowsCount: 1,
    }));
  return [guide, ...tabs];
}
