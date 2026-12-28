/**
 * What a native speaker has read (suveryn-tracker#148; the languages decision, rule 7): per language, each review's role
 * and place and its date, and the sentences read in it. Each repository keeps its own, `docs/texts-reviewed/<lang>.json`,
 * for the sentences it holds. A sentence is kept by its ID with a mark made from the English and the wording that were
 * read, so a change to either opens it again: the next workbook says so. Never a person's name.
 */
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import type { Row } from "./workbook";

export type Review = { by: string; date: string; read: Record<string, string> };
export type Reviews = { _about: string; reviews: Review[] };
export const REPOS = ["core", "appliance", "packs"] as const;
export type Repo = (typeof REPOS)[number];

export const recordPath = (lang: string) => `docs/texts-reviewed/${lang}.json`;
const ABOUT = "The sentences a native speaker has read, by review: a role and a place, never a name. Written by core's " +
  "translations:import; how it works: suveryn-core, docs/translations.md.";

/** A row's ID as "core" and the rest of it. */
export function repoOf(id: string): [Repo, string] {
  const colon = id.indexOf(":");
  return [id.slice(0, colon) as Repo, id.slice(colon + 1)];
}

/** What was read: the English and the wording beside it. */
export const markOf = (row: Pick<Row, "source" | "current">): string =>
  createHash("sha256").update(JSON.stringify([row.source, row.current])).digest("hex").slice(0, 16);

/** Every repository's record for a language, as one: a row's ID and the mark it was last read with. */
export function readMarks(folders: Record<Repo, string>, lang: string): Map<string, string> {
  return new Map(REPOS.flatMap((repo) => {
    const path = join(folders[repo], recordPath(lang));
    const kept: Reviews | undefined = existsSync(path) ? JSON.parse(readFileSync(path, "utf8")) : undefined;
    return (kept?.reviews ?? []).flatMap((r) => Object.entries(r.read).map(([id, mark]): [string, string] => [`${repo}:${id}`, mark]));
  }));
}

/** A repository's record with these rows read by `by` on `date`: a sentence stands in its last review only. */
export function recorded(kept: string | undefined, by: string, date: string, rows: Row[]): string {
  const read = Object.fromEntries(rows.map((r) => [repoOf(r.id)[1], markOf(r)]));
  const before: Review[] = (kept === undefined ? [] : (JSON.parse(kept) as Reviews).reviews)
    .map((r) => ({ ...r, read: Object.fromEntries(Object.entries(r.read).filter(([id]) => !(id in read))) }));
  const same = before.find((r) => r.by === by && r.date === date);
  if (same) same.read = { ...same.read, ...read };
  else before.push({ by, date, read });
  const reviews = before.filter((r) => Object.keys(r.read).length > 0);
  return JSON.stringify({ _about: ABOUT, reviews } satisfies Reviews, null, 2) + "\n";
}
