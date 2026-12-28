/**
 * A reviewer's wording back into the text a file holds (suveryn-tracker#148): the reverse of `variants.ts`. A row is
 * one variant of a sentence with its values as `[name]`; the message is put together again from all its rows, each
 * either the reviewer's wording or the sentence as it is now, in the notation its place has:
 *
 * - `icu`: the chat's and the web setup's messages, written by FormatJS's own printer (`printer.js`, the library that
 *   reads them). A rewritten message holds whole sentences in its options, as docs/translations.md asks.
 * - `java`: Keycloak's sign-in pages and e-mails (`{0}`, a doubled apostrophe, `{0,choice,…}`).
 * - `i18next`: Keycloak's account console (`{{name}}`).
 * - `braces`: a JSON file's `{name}` (the packs, the gateway, the installer).
 * - `plain`: a text without values.
 *
 * What it makes is read back by `variants.ts` before it counts: every row must say what it should, else nothing is
 * taken and the reason says so.
 */
import { doPrintAST } from "@formatjs/icu-messageformat-parser/printer.js";
import { choiceAsPlural, type Entry } from "./sources";
import { chosen, LITERAL, parse, PLURAL, POUND, SELECT, TAG, valuesOf, variants, type Choice, type Node } from "./variants";

export type Notation = "icu" | "java" | "i18next" | "braces" | "plain";
/** One row of the message: its choices, and its sentence as it has to read. `reworded`: the reviewer's. */
export type Sentence = { choices: Choice[]; text: string; reworded: boolean };
export type Rebuilt = { text: string } | { refused: string };

const TOKEN = /\[([\w.]+)\]/g;
const I18NEXT_VALUE = /\{\{\s*-?\s*([\w.]+)\s*\}\}/g;

/** The names of an entry's values, in either language. */
export function valueNames(e: Entry): Set<string> {
  const texts = [e.source, e.target ?? ""];
  return new Set(e.i18next ? texts.flatMap((t) => [...t.matchAll(I18NEXT_VALUE)].map((m) => m[1])) : texts.flatMap(valuesOf));
}

/** The values a sentence shows, in the order they come: `[name]` for a value the entry has. */
export const tokensOf = (text: string, names: Set<string>): string[] => [...text.matchAll(TOKEN)].map((m) => m[1]).filter((n) => names.has(n));

/** The parts of the sentence a row's choices lead to; a "#" keeps the name of what it counts. */
function partsOf(nodes: Node[], choices: Choice[], locale: string, counted = ""): Node[] {
  return nodes.flatMap((node) => {
    if (node.type === POUND) return [{ type: POUND, value: counted }];
    if (node.type === SELECT || node.type === PLURAL)
      return partsOf(chosen(node, choices, locale)?.value ?? [], choices, locale, node.type === PLURAL ? node.value : counted);
    return node.type === TAG ? partsOf(node.children ?? [], choices, locale, counted) : [node];
  });
}

/** A wording as a message's parts: each `[name]` the value as the message has it now, in this row or else anywhere. */
function partsFrom(text: string, names: Set<string>, choices: Choice[], known: Node[]): Node[] {
  const out: Node[] = [];
  let from = 0;
  for (const m of text.matchAll(TOKEN)) {
    if (!names.has(m[1])) continue;
    if (m.index > from) out.push({ type: LITERAL, value: text.slice(from, m.index) });
    const counts = choices.some((c) => c.plural && c.name === m[1]);
    out.push(known.find((n) => n.type !== LITERAL && n.value === m[1]) ?? { type: counts ? POUND : 1, value: m[1] });
    from = m.index + m[0].length;
  }
  if (from < text.length) out.push({ type: LITERAL, value: text.slice(from) });
  return out;
}

/** The parts printed inside the plurals they stand in: "#" belongs to the innermost, any other count is a number. */
function print(parts: Node[], innermost: string | undefined): string {
  const own = parts.map((n) => (n.type !== POUND ? n : n.value === innermost ? { type: POUND } : { type: 2, value: n.value, style: null }));
  return doPrintAST(own as unknown as Parameters<typeof doPrintAST>[0], innermost !== undefined);
}

type Path = { choices: Choice[]; parts: Node[] };

/** The rows as one message: an option per choice, in the rows' order. null when they don't choose in the same order. */
function nested(rows: Path[], innermost?: string): string | null {
  const first = rows[0].choices[0];
  if (!first) return rows.length === 1 ? print(rows[0].parts, innermost) : null;
  if (rows.some((r) => r.choices[0]?.name !== first.name)) return null;
  const options: string[] = [];
  for (const key of new Set(rows.map((r) => r.choices[0].key))) {
    const inside = nested(rows.filter((r) => r.choices[0].key === key).map((r) => ({ ...r, choices: r.choices.slice(1) })), first.plural ? first.name : innermost);
    if (inside === null) return null;
    options.push(`${key} {${inside}}`);
  }
  return `{${first.name}, ${first.plural ? "plural" : "select"}, ${options.join(" ")}}`;
}

/** Whether a message says each row as it should. */
function says(e: Entry, text: string, sentences: Sentence[], locale: string): boolean {
  const id = (choices: Choice[]) => choices.map((c) => `${c.name}=${c.key}`).join("&");
  const now = new Map(variants(e.source, text, locale).map((v) => [id(v.choices), v.target]));
  return sentences.every((s) => now.get(id(s.choices)) === s.text);
}

function message(e: Entry, sentences: Sentence[], locale: string): Rebuilt {
  const names = valueNames(e);
  const en = e.source === "" ? [] : parse(e.source, "en") ?? [];
  const own = e.target ? parse(e.target, locale) : null;
  const model = own ?? en;
  const all = sentences.flatMap((s) => [...partsOf(model, s.choices, locale), ...partsOf(en, s.choices, "en")]);
  const rows = sentences.map((s) => {
    const now = partsOf(model, s.choices, locale);
    return { ...s, parts: s.reworded || !own ? partsFrom(s.text, names, s.choices, [...now, ...all]) : now };
  });
  // an option the message doesn't have and nobody reworded falls back as it did; if that no longer says it, it is written
  const has = (choices: Choice[]) => {
    let ok = true;
    const walk = (nodes: Node[]) => nodes.forEach((n) => {
      if (n.type !== SELECT && n.type !== PLURAL) return;
      const key = choices.find((c) => c.name === n.value)?.key;
      if (key !== undefined && !n.options?.[key]) ok = false;
      walk(chosen(n, choices, locale)?.value ?? []);
    });
    walk(model);
    return ok;
  };
  for (const some of [rows.filter((r) => r.reworded || has(r.choices)), rows]) {
    const text = some.length ? nested(some) : null;
    if (text !== null && parse(text, locale) && says(e, text, sentences, locale)) return { text };
  }
  return { refused: "its variants can't be put back together: change it by hand" };
}

/** A Java choice, the whole text ("{0,choice,0#minuten|1#minuut|1<minuten}"), from its rows. */
function javaChoice(e: Entry, sentences: Sentence[], locale: string): Rebuilt {
  const byHand = { refused: "a Java choice inside a sentence: change it by hand" };
  const only = parse(e.target || e.source, locale);
  if (only?.length !== 1 || only[0].type !== PLURAL || sentences.some((s) => s.choices.length !== 1 || s.text.includes("|") || valuesOf(s.text).length)) return byHand;
  const exact = sentences.filter((s) => s.choices[0].key.startsWith("=")).map((s) => ({ n: s.choices[0].key.slice(1), text: s.text }));
  const other = sentences.find((s) => s.choices[0].key === "other");
  if (!exact.length || !other || exact.length + 1 !== sentences.length) return byHand;
  const quoted = (t: string) => t.replace(/'/g, "''");
  const text = `{${only[0].value},choice,${exact.map((o) => `${o.n}#${quoted(o.text)}`).join("|")}|${exact.at(-1)!.n}<${quoted(other.text)}}`;
  return says(e, choiceAsPlural(text), sentences, locale) ? { text } : byHand;
}

/** The text a file must hold for its rows to read as `sentences` (every row of the entry). */
export function rebuild(e: Entry, notation: Notation, sentences: Sentence[], locale: string): Rebuilt {
  if (notation === "java" && sentences.some((s) => s.choices.length)) return javaChoice(e, sentences, locale);
  if (notation === "icu" || notation === "java") return message(e, sentences, locale);
  const { text } = sentences[0];
  const names = valueNames(e);
  if (notation === "plain") return tokensOf(text, names).length ? { refused: "this sentence has no values" } : { text };
  if (notation === "braces") return { text: text.replace(TOKEN, (all, name: string) => (names.has(name) ? `{${name}}` : all)) };
  const written = new Map([e.source, e.target ?? ""].flatMap((t) => [...t.matchAll(I18NEXT_VALUE)].map((m): [string, string] => [m[1], m[0]])));
  return { text: text.replace(TOKEN, (all, name: string) => written.get(name) ?? all) };
}
