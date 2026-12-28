/**
 * Where sūveryn's sentences are read from for a review (suveryn-tracker#148; docs/translations.md, "Where the text
 * lives"), each in its own format: the chat's and the web setup's tables, a pack's text files and calendar, the
 * sign-in theme's `.properties` with Keycloak's own words, the console installer's JSON and the gateway's words. Each
 * reader gives entries: the file the reviewed language's sentence lives in and its key there, the English, the
 * reviewed language's text and the translator's note. A sentence either language has is read: one only the reviewed
 * language has comes with no English. Only reading here: `edit.ts` writes.
 */
import type { Note } from "../i18n/message";
import tabRules from "./tabs.json";

/** One sentence (or message) of one place. */
export type Entry = {
  tab: string;
  /** Which part of sūveryn shows it, as the workbook's words name it: chat, setup, pack, calendar, login, account,
   *  email, installer, gateway. */
  place: string;
  /** The file the reviewed language's sentence lives in, by repository: "core:packages/chat-ui/src/i18n/nl.ts". */
  file: string;
  /** Its key in that file, by segment: ["messages", "answer.empty"]. */
  path: string[];
  /** The English; "" when only the reviewed language has the sentence. */
  source: string;
  target: string | undefined;
  note: string;
  max?: number;
  /** A pair of entries that are one plural in their file (the installer's `_one`/`_many`): which of the two. */
  form?: "one" | "many";
  /** How the row names it, when not by its key (a pack's sentence, with its pack). */
  shown?: string;
  /** Keycloak's own words, which sūveryn's theme doesn't word itself (yet): a correction goes into the theme. */
  keycloak?: true;
  /** Not a message but i18next's text (the account console): `{{name}}` values, a plural by the key's `_one`, `_other`. */
  i18next?: true;
};

type Table = { [key: string]: unknown };

/** A table's sentences by path: a string, or a message (`m(…)`, its `.text`); objects and lists by their keys. */
export function flatten(table: unknown, prefix: string[] = []): [string[], string][] {
  if (typeof table === "string") return [[prefix, table]];
  const text = typeof table === "function" ? (table as unknown as { text?: unknown }).text : undefined;
  if (typeof text === "string") return [[prefix, text]];
  if (table && typeof table === "object")
    return Object.entries(table as Table).flatMap(([k, v]) => flatten(v, [...prefix, k]));
  return [];
}

/** What a table holds at a path: a string, a message, a table; undefined when nothing. */
function at(table: unknown, path: string[]): unknown {
  return path.reduce<unknown>((here, part) => (here && typeof here === "object" ? (here as Table)[part] : undefined), table);
}

/** The English's sentences and then those only the reviewed language has, each with both texts. */
function both(en: unknown, target: unknown): { path: string[]; source: string; target: string | undefined }[] {
  const theirs = new Map(flatten(target).map(([p, t]) => [JSON.stringify(p), t]));
  const ours = flatten(en);
  const known = new Set(ours.map(([p]) => JSON.stringify(p)));
  return [
    ...ours.map(([path, source]) => ({ path, source, target: theirs.get(JSON.stringify(path)) })),
    ...flatten(target).filter(([p]) => !known.has(JSON.stringify(p))).map(([path, t]) => ({ path, source: "", target: t })),
  ];
}

/** An entry's note: its own, else the nearest table's that holds it ("a table can have one for all of it"). */
export function noteOf(notes: unknown, path: string[]): { note: string; max?: number } {
  let found: Note | undefined;
  let here: unknown = notes;
  for (const part of path) {
    if (!here || typeof here !== "object") break;
    here = (here as Table)[part];
    if (typeof here === "string" || (here && typeof here === "object" && "note" in here && typeof (here as { note: unknown }).note === "string")) found = here as Note;
  }
  if (found === undefined) return { note: "" };
  return typeof found === "string" ? { note: found } : { note: found.note, max: found.max };
}

/** The tab a chat entry is read in: the rule that names it or whose start its name has, else the chat screens. A code's
 *  sentence (under `messages`) by its code: "backup.busy" is the administration's. */
export function chatTab(path: string[]): string {
  const name = (path[0] === "messages" || path[0] === "messagesBare") && path.length > 1 ? path[1] : path[0];
  const rules: { tab: string; keys?: string[]; starts?: string[] }[] = tabRules.chat;
  return rules.find((r) => r.keys?.includes(name) || r.starts?.some((s) => name.startsWith(s)))?.tab ?? "chat";
}

/** A table that is a file of its own and spread into the chat's and the web setup's under `under` (the backup
 *  service's words): a sentence that is still that file's is read as that file's, once. */
export type Shared = { file: string; under: string[]; en: Table; target: Table | undefined };

/** The chat's or the web setup's table: English, the reviewed language's and the notes, by the same keys. */
export function tableEntries(place: "chat" | "setup", file: string, en: unknown, target: unknown, notes: unknown,
                             shared: Shared[] = []): Entry[] {
  return both(en, target).map(({ path, source, target: t }) => {
    const key = path[path.length - 1];
    const from = shared.find((s) => path.length === s.under.length + 1 && s.under.every((p, i) => path[i] === p) && key in s.en
      && at(en, path) === s.en[key] && (target === undefined || at(target, path) === s.target?.[key]));
    return {
      tab: place === "setup" ? "setup" : chatTab(path), place, file: from ? from.file : file, path: from ? [key] : path,
      source, target: t, ...noteOf(notes, path),
    };
  });
}

/** What each part of a pack's text file is, for its note: the pack's own file has no `_about`. */
const PACK_PARTS: Record<string, string> = {
  title: "A playbook's name, in the menu and over its conversation.",
  summary: "A playbook's one line under its name in the menu.",
  factsTitle: "The heading over the playbook's list of facts.",
  labels: "A fact's label, in the list of facts and on its card. A label after a dot (sellers.name) is a field of each entry of a list.",
  questions: "What the playbook asks the person at a step, in the conversation.",
  steps: "A step's name, where the conversation and the panel say where the run is.",
  checks: "A check of the facts, shown at the checkpoint with whether it holds.",
  caseTypes: "A kind of case, in the menu when a case is made.",
};

/** A pack's text file: as `jsonEntries`, each with what its part is as its note and shown by its key in the pack. */
export function packEntries(file: string, en: Table, target: Table | undefined): Entry[] {
  return jsonEntries("playbooks", "pack", file, en, target).map((e) => ({
    ...e, shown: e.path.join("."), note: PACK_PARTS[e.path[1]] ?? PACK_PARTS[e.path[0]] ?? "",
  }));
}

/** A JSON text file of words (a pack's, the installer's, the gateway's): strings by key; `_about` is the note for all
 *  of it and is no sentence. */
export function jsonEntries(tab: string, place: string, file: string, en: Table, target: Table | undefined): Entry[] {
  const about = typeof en._about === "string" ? en._about : "";
  return both(en, target ?? {}).filter(({ path }) => !path.includes("_about")).map(({ path, source, target: t }) => ({
    tab, place, file, path, source, target: t, note: about,
  }));
}

/** The installer's file: as `jsonEntries`, with its one plural pair (`<key>_one`, `<key>_many`) marked as such. */
export function installerEntries(file: string, en: Table, target: Table | undefined): Entry[] {
  return jsonEntries("installer", "installer", file, en, target).map((e) => {
    const key = e.path[0];
    const form = e.path.length === 1 ? /_(one|many)$/.exec(key)?.[1] as "one" | "many" | undefined : undefined;
    return form && (form === "one" ? `${key.slice(0, -4)}_many` : `${key.slice(0, -5)}_one`) in en ? { ...e, form } : e;
  });
}

const CALENDAR_NOTE = "The days a term is counted in, named in the note under every date the playbook works out " +
  "(\"Worked out: … (Monday to Friday, Belgian public holidays)\"): lower case, as it follows an opening bracket.";

/** A pack's calendar: its name by language under `name:` in the YAML (the one sentence it has), a line per language
 *  or `{en: …, nl: …}`. Read by hand, not with a YAML parser: these two forms are all a calendar's name is written in
 *  (`packages/playbooks`), and the chat UI has no YAML dependency. None when its name can't be read so. */
export function calendarEntries(file: string, yaml: string, lang: string): Entry[] {
  const flow = /^name:[ \t]*\{(.*)\}[ \t]*$/m.exec(yaml)?.[1];
  const block = flow === undefined ? /^name:[ \t]*\r?\n((?:[ \t]+[\w-]+:.*\r?\n?)+)/m.exec(yaml)?.[1] ?? "" : flow.split(",").join("\n");
  const names = new Map([...block.matchAll(/^[ \t]*([\w-]+):[ \t]*(.*?)[ \t]*$/gm)].map((m) => [m[1], m[2].replace(/^(["'])(.*)\1$/, "$2")]));
  if (!names.has("en")) return [];
  return [{ tab: "playbooks", place: "calendar", file, path: ["name", lang], source: names.get("en")!, target: names.get(lang), note: CALENDAR_NOTE }];
}

/**
 * A Java `.properties` file (Keycloak's message bundles): `key=value` by line, `#` and `!` comments, a backslash
 * at a line's end continuing it, and `\uXXXX`, `\t`, `\n`, `\\` escapes. A section comment (`# ---- …`) becomes the
 * note of the keys under it. Our own reader: a maintained parser (`properties-reader`, `dot-properties`) would be a
 * dependency for these twenty lines, and none of them keeps the section comments.
 */
export const readProperties = (text: string): { key: string; value: string; section: string }[] =>
  propertyLines(text).map(({ key, value, section }) => ({ key, value, section }));

/** The same, each with the first and the last line it takes in the file (from 0), for writing it back. */
export function propertyLines(text: string): { key: string; value: string; section: string; from: number; to: number }[] {
  const out: { key: string; value: string; section: string; from: number; to: number }[] = [];
  const lines = text.split(/\r?\n/);
  let section = "";
  for (let i = 0; i < lines.length; i++) {
    const from = i;
    let line = lines[i].replace(/^\s+/, "");
    if (!line) continue;
    if (line.startsWith("#") || line.startsWith("!")) {
      const heading = /^#\s*-{2,}\s*(.*)$/.exec(line);
      if (heading) section = heading[1].trim();
      continue;
    }
    while (/(^|[^\\])(\\\\)*\\$/.test(line) && i + 1 < lines.length) line = line.slice(0, -1) + lines[++i].replace(/^\s+/, "");
    const split = /^((?:[^\\=:\s]|\\.)*)\s*[=:\s]\s*(.*)$/.exec(line);
    const unescape = (s: string) => s.replace(/\\u([0-9a-fA-F]{4})|\\(.)/g, (_, hex: string, ch: string) =>
      hex ? String.fromCharCode(parseInt(hex, 16)) : ({ t: "\t", n: "\n", r: "\r", f: "\f" } as Record<string, string>)[ch] ?? ch);
    if (split) out.push({ key: unescape(split[1]), value: unescape(split[2]), section, from, to: i });
  }
  return out;
}

const PROPERTIES_NOTE = "On Keycloak's pages: [0], [1] … are filled in by Keycloak, in that order.";
const ACCOUNT_NOTE = "In Keycloak's account console: [0], [name] … are filled in by Keycloak.";
const TAGS_NOTE = "<0>…</0> marks words the console shows apart (bold, a link): keep the marks around the same words.";

/**
 * A Java MessageFormat choice (`{0,choice,0#minutes|1#minute|1<minutes}`, Keycloak's e-mails) as a message's plural
 * (`{0, plural, =0 {minutes} =1 {minute} other {minutes}}`), so its variants are rows: `n#` is that number, `n<` (the
 * last) every number above; without one the last option is also every number above. A choice of another shape is left
 * as it is. The import writes it back as Java's (`rebuild.ts`).
 */
export function choiceAsPlural(text: string): string {
  return text.replace(/\{(\w+)\s*,\s*choice\s*,([^{}]*)\}/g, (whole, name: string, body: string) => {
    const options = body.split("|").map((o) => /^\s*(\d+)\s*([#<])([\s\S]*)$/.exec(o));
    if (options.some((o) => !o) || options.slice(0, -1).some((o) => o![2] === "<")) return whole;
    const last = options[options.length - 1]!;
    const parts = options.map((o) => (o![2] === "#" ? `=${o![1]} {${o![3]}}` : `other {${o![3]}}`));
    return `{${name}, plural, ${parts.join(" ")}${last[2] === "#" ? ` other {${last[3]}}` : ""}}`;
  });
}
const KEYCLOAK_NOTE = "Keycloak's own wording, which sūveryn uses as it is; a correction is kept in sūveryn's theme.";

/** A theme's texts and Keycloak's under it, each a `.properties` text per language, the theme's own first. */
export type Bundles = { ours: { en?: string; target?: string }; keycloak: { en: string[]; target: string[] } };

/**
 * A sign-in theme's sentences (login, account, email): sūveryn's own (its theme's `.properties`, in either language),
 * and Keycloak's own words that its pages show (`keys`; every one Keycloak has when null), by the theme's file, where
 * a correction goes. The English is the theme's, else Keycloak's; the reviewed language's the theme's, else Keycloak's
 * (none: Keycloak shows its English). A key the realm switches off (`leaveOut`) is left out, ours too. The account
 * console's text is i18next's, read as it is (`i18next`); a Java choice of the others is read as a plural.
 */
export function keycloakEntries(theme: "login" | "account" | "email", file: string, bundles: Bundles, keys: string[] | null,
                                leaveOut: (key: string) => boolean = () => false): Entry[] {
  // the sign-in pages and e-mails are Java's MessageFormat: a choice ({0,choice,…}) is read as a message's plural
  const value = (v: string) => (theme === "account" ? v : choiceAsPlural(v));
  const read = (texts: (string | undefined)[]) => {
    const out = new Map<string, { value: string; section: string }>();
    for (const text of texts) for (const p of readProperties(text ?? "")) if (!out.has(p.key)) out.set(p.key, { ...p, value: value(p.value) });
    return out;
  };
  const oursEn = read([bundles.ours.en]), oursTarget = read([bundles.ours.target]);
  const kcEn = read(bundles.keycloak.en), kcTarget = read(bundles.keycloak.target);
  const names = [...new Set([...oursEn.keys(), ...oursTarget.keys(), ...(keys ?? [...kcEn.keys()]).filter((k) => kcEn.has(k) || kcTarget.has(k))])]
    .filter((key) => !leaveOut(key));
  return names.map((key) => {
    const own = oursTarget.get(key);
    const section = (oursEn.get(key) ?? own)?.section ?? "";
    const source = (oursEn.get(key) ?? kcEn.get(key))?.value ?? "";
    const target = (own ?? kcTarget.get(key))?.value;
    const tags = theme === "account" && /<\d+>/.test(source + (target ?? "")) ? TAGS_NOTE : "";
    return {
      tab: "signin", place: theme, file, path: [key], source, target,
      note: [section && `${section}.`, own ? "" : KEYCLOAK_NOTE, theme === "account" ? ACCOUNT_NOTE : PROPERTIES_NOTE, tags].filter(Boolean).join(" "),
      ...(own ? {} : { keycloak: true as const }), ...(theme === "account" ? { i18next: true as const } : {}),
    };
  });
}

/** The message keys a Keycloak template uses (`msg("…")`, `advancedMsg("…")`, and a macro's `label="…"`, which the
 *  buttons' macro says with `msg(label)`), and the templates it brings in. */
export function templateKeys(ftl: string): { keys: string[]; uses: string[] } {
  const keys = [...ftl.matchAll(/\b(?:(?:msg|advancedMsg)\(\s*|label\s*=\s*)["']([\w.-]*\w)["']/g)].map((m) => m[1]);
  const uses = [...ftl.matchAll(/<#(?:import|include)\s+"([^"]+\.ftl)"/g)].map((m) => m[1]);
  return { keys: [...new Set(keys)], uses: [...new Set(uses)] };
}
