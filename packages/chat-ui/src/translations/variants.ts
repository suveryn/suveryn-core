/**
 * A sentence as a reviewer reads it (suveryn-tracker#148): one row per variant, nothing of the notation left.
 *
 * A message in ICU MessageFormat (docs/translations.md, "Text, not code") with a plural or a choice is several
 * sentences in one: "{n, plural, one {# pagina} other {# pagina''s}}". A notary reviewing the Dutch reads it as two
 * rows, "[n] pagina" for 1 and "[n] pagina's" for 2, and the import puts the message back together.
 *
 * The variants are the options either message has, the English's and the reviewed language's, so a form only the
 * translation has (a French "=0") is read too. A plural is read in the reviewed language's forms (CLDR): each option
 * says the numbers it is shown for, the first of each form. A form neither message has is shown by "other" and read
 * in that row (French "many" when neither says it: "n = 2, 1 000 000"); an option no number reaches (a "one" beside
 * "=1" in Dutch) is no row.
 *
 * In a row: a value is `[name]`; the number a plural counts is `[name]` too; an apostrophe is one apostrophe.
 */
import { IntlMessageFormat } from "intl-messageformat";
import { pluralForm, pluralForms } from "../i18n/format";

/** A choice made along the way: the value it chooses by, which of its options, and for a plural the numbers that
 *  show it (the first of each plural form it is shown for). */
export type Choice = { name: string; key: string; plural?: true; numbers?: number[] };
/** One variant: the choices that lead to it ([] for a sentence without any), and its text in each language. */
export type Variant = { choices: Choice[]; source: string; target: string };

/** A part of a message as FormatJS reads it. */
export type Node = {
  type: number;
  value?: string;
  options?: Record<string, { value: Node[] }>;
  children?: Node[];
};
export const LITERAL = 0, SELECT = 5, PLURAL = 6, POUND = 7, TAG = 8;

/** The numbers a plural is tried with, 0 last: the first of each form names it ("n = 1", "n = 13" beside =1 to =12). */
const SAMPLE = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 20, 21, 22, 100, 101, 1000000, 0];

/** A message's parts; null for a text that isn't a valid message. */
export function parse(text: string, locale: string): Node[] | null {
  try {
    return new IntlMessageFormat(text, locale, undefined, { ignoreTag: true }).getAst() as unknown as Node[];
  } catch {
    return null;
  }
}

type Chooser = { plural: boolean; keys: string[] };

/** Every plural and select of the messages by the value it chooses by, with the options any of them has. */
function choosers(messages: Node[][]): Map<string, Chooser> {
  const out = new Map<string, Chooser>();
  const walk = (nodes: Node[]) => nodes.forEach((node) => {
    if (node.type === SELECT || node.type === PLURAL) {
      const c = out.get(node.value ?? "") ?? { plural: node.type === PLURAL, keys: [] };
      for (const key of Object.keys(node.options ?? {})) if (!c.keys.includes(key)) c.keys.push(key);
      out.set(node.value ?? "", c);
      Object.values(node.options ?? {}).forEach((o) => walk(o.value));
    }
    if (node.type === TAG) walk(node.children ?? []);
  });
  messages.forEach(walk);
  return out;
}

/** A plural's rows in `locale`: each option with the numbers that show it, exact ones first, then the forms in CLDR's
 *  order; a form no option has goes to "other", and an option no number reaches is left out. */
function pluralRows(keys: string[], locale: string): Choice[] {
  const exact = keys.filter((k) => k.startsWith("=")).sort((a, b) => Number(a.slice(1)) - Number(b.slice(1)));
  const taken = new Set(exact.map((k) => Number(k.slice(1))));
  const numbers = new Map<string, number[]>(exact.map((k) => [k, [Number(k.slice(1))]]));
  const firstOf = new Set<string>();
  for (const n of SAMPLE) {
    if (taken.has(n)) continue;
    const form = pluralForm(n, locale);
    if (firstOf.has(form)) continue;
    firstOf.add(form);
    const key = keys.includes(form) ? form : "other";
    numbers.set(key, [...(numbers.get(key) ?? []), n]);
  }
  const forms = pluralForms(locale).filter((f) => keys.includes(f) || f === "other");
  return [...exact, ...forms].filter((k) => numbers.has(k)).map((key) => ({ name: "", key, plural: true, numbers: numbers.get(key) }));
}

/** Every path through a message's choices, in reading order: [] for a sentence without any. */
function paths(nodes: Node[], rows: (node: Node) => Choice[]): Choice[][] {
  let out: Choice[][] = [[]];
  for (const node of nodes) {
    let here: Choice[][] | null = null;
    if (node.type === SELECT || node.type === PLURAL) {
      here = rows(node).flatMap((choice) => {
        const option = node.options?.[choice.key] ?? node.options?.other;
        return paths(option?.value ?? [], rows).map((rest) => [choice, ...rest]);
      });
    } else if (node.type === TAG) {
      here = paths(node.children ?? [], rows);
    }
    if (here) out = out.flatMap((before) => here.map((after) => [...before, ...after]));
  }
  return out;
}

/** The option of a plural or a choice a path takes. One the message doesn't have is what it would show: for an exact
 *  number, its plural form's option; else its `other`. */
export function chosen(node: Node, choices: Choice[], locale: string): { value: Node[] } | undefined {
  const key = choices.find((c) => c.name === node.value)?.key ?? "other";
  const form = node.type === PLURAL && key.startsWith("=") ? pluralForm(Number(key.slice(1)), locale) : "other";
  return node.options?.[key] ?? node.options?.[form] ?? node.options?.other;
}

/** The sentence a path leads to in a message of `locale`, values as `[name]`. */
function render(nodes: Node[], choices: Choice[], locale: string, counted = ""): string {
  return nodes.map((node) => {
    switch (node.type) {
      case LITERAL: return node.value ?? "";
      case POUND: return `[${counted}]`;
      case SELECT: return render(chosen(node, choices, locale)?.value ?? [], choices, locale, counted);
      case PLURAL: return render(chosen(node, choices, locale)?.value ?? [], choices, locale, node.value ?? counted);
      case TAG: return render(node.children ?? [], choices, locale, counted);
      default: return `[${node.value ?? ""}]`;  // a value: {name}, {n, number}, a date
    }
  }).join("");
}

/**
 * A message's variants, for reviewing it in `locale`: the paths through the options of both messages; each variant
 * has the English sentence and the current translation's (empty when there is none). A text that isn't a valid
 * message is one variant, as it is. With no English (a sentence only the reviewed language has), the translation's
 * own options make the paths.
 */
export function variants(source: string, target: string | undefined, locale: string): Variant[] {
  const s = source === "" ? [] : parse(source, "en");
  const t = target === undefined || target === "" ? null : parse(target, locale);
  if (!s || (source === "" && !t)) return [{ choices: [], source, target: target ?? "" }];
  const by = choosers(t ? [s, t] : [s]);
  const rows = (node: Node): Choice[] => {
    const c = by.get(node.value ?? "")!;
    const choices = [...c.keys.filter((k) => k !== "other"), ...c.keys.filter((k) => k === "other")];  // "other" last
    const options: Choice[] = c.plural ? pluralRows(c.keys, locale) : choices.map((key) => ({ name: "", key }));
    return options.map((r) => ({ ...r, name: node.value ?? "" }));
  };
  const seen = new Set<string>();
  const all = source === "" ? paths(t!, rows) : [...paths(s, rows), ...(t ? paths(t, rows) : [])];
  return all.filter((choices) => {
    const id = choices.map((c) => `${c.name}=${c.key}`).join("&");
    if (seen.has(id)) return false;
    seen.add(id);
    return true;
  }).map((choices) => ({
    choices,
    source: source === "" ? "" : render(s, choices, "en"),
    target: t ? render(t, choices, locale) : (target ?? ""),
  }));
}

/** The values a message has, by name (`why`, `n`), for their notes: none for a text that isn't a message. */
export function valuesOf(text: string): string[] {
  const out: string[] = [];
  const walk = (list: Node[]) => list.forEach((node) => {
    if (node.type !== LITERAL && node.type !== POUND && node.type !== TAG && node.value && !out.includes(node.value)) out.push(node.value);
    Object.values(node.options ?? {}).forEach((o) => walk(o.value));
    walk(node.children ?? []);
  });
  walk(parse(text, "en") ?? []);
  return out;
}
