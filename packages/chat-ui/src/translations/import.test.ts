import { readFileSync } from "node:fs";
import JSZip from "jszip";
import { describe, expect, it } from "vitest";
import { backupMessages as backupsNl } from "../i18n/backups/nl";
import en from "../i18n/en";
import fr from "../i18n/fr";
import { LANGS, type Lang } from "../i18n/languages";
import nl from "../i18n/nl";
import setupEn from "../setup/i18n/en";
import setupFr from "../setup/i18n/fr";
import setupNl from "../setup/i18n/nl";
import { edit, OWN_SECTION, spotsIn } from "./edit";
import { rebuild } from "./rebuild";
import { markOf, recorded, type Reviews } from "./record";
import { apply, dayOf, errorCells, langOf, readReturned, reportOf, type Sheets } from "./returned";
import { installerEntries, jsonEntries, keycloakEntries, readProperties, tableEntries, type Entry } from "./sources";
import { rowsOf, sheetsOf, WORDS, type Row } from "./workbook";

const file = (path: string) => readFileSync(new URL(`../../${path}`, import.meta.url), "utf8");
const entry = (source: string, target: string | undefined, more: Partial<Entry> = {}): Entry =>
  ({ tab: "chat", place: "chat", file: "core:t/nl.ts", path: ["a"], source, target, note: "", ...more });

/** A table's file with one sentence, as the chat's are written. */
const table = (value: string) => `const { m } = messagesIn("nl");\nconst nl: Messages = {\n  // kept\n  a: ${value},\n  b: "Stays",\n};\nexport default nl;\n`;

/** The workbook of these rows as read-excel-file gives it, filled in by a reviewer: by ID, what they put in. */
function filled(rows: Row[], lang: Lang, put: Record<string, { ok?: string; wording?: string; comment?: string; source?: string; current?: string }>,
                record: [unknown, unknown] = ["notary, Ghent", new Date("2027-01-15T00:00:00Z")]): Sheets {
  const w = WORDS[lang].columns;
  return sheetsOf(rows, lang, "today").map((s, i) => {
    const data = s.data.map((line) => line.map((c) => c.value ?? null)) as Sheets[number]["data"];
    if (i === 0) {
      data[2][1] = record[0] as string;
      data[3][1] = record[1] as Date;
    } else {
      const at = (name: string) => data[0].indexOf(name);
      for (const line of data.slice(1)) {
        const p = put[String(line[at(w.id)]).split("#")[1]];
        if (!p) continue;
        if (p.ok) line[at(w.ok)] = p.ok;
        if (p.wording) line[at(w.proposal)] = p.wording;
        if (p.comment) line[at(w.comment)] = p.comment;
        if (p.source) line[at(w.source)] = p.source;
        if (p.current) line[at(w.current)] = p.current;
      }
    }
    return { sheet: s.sheet, data };
  });
}

/** What a wording does to one entry in its file: the file's new text, or why it wasn't taken. */
function back(e: Entry, source: string, put: Record<string, string>, lang: Lang = "nl"): string {
  const rows = rowsOf([e], lang);
  const read = readReturned(filled(rows, lang, Object.fromEntries(Object.entries(put).map(([id, wording]) => [id, { wording }]))), lang, rows);
  const files = apply(read, rows, () => source);
  return read.refused[0]?.why ?? files.get(e.file)!;
}

describe("a reviewer's wording back in its file (suveryn-tracker#148)", () => {
  it("puts a message back together, a row's wording in its own variant and the others as they were", () => {
    const now = "{n, plural, other {# sheets} one {# sheet}}";
    const e = entry("{n, plural, one {# page} other {# pages}}", now);
    expect(back(e, table(`m("${now}")`), { "/a?n=other": "[n] leaves, at five o'clock" }))
      .toBe(table(`m("{n, plural, one {# sheet} other {# leaves, at five o''clock}}")`));
  });

  it("keeps a value as the message formats it, and a count apart from the plural it stands outside of", () => {
    const now = "{role, select, reader {{who} studies {n, number} of {total, plural, one {# part} other {# parts}}} other {{who} is busy}}";
    const e = entry(now, now);
    expect(back(e, table(`m("${now}")`), { "/a?role=reader&total=other": "[total] parts, [n] of them by [who]" })).toContain(
      "{role, select, reader {{total, plural, one {{who} studies {n, number} of # part} other {# parts, {n, number} of them by {who}}}} other {{who} is busy}}");
  });

  it("adds an option only when a wording or what it showed asks for it", () => {
    const e = entry("{n, plural, =0 {None} one {# file} other {# files}}", "{n, plural, one {# paper} other {# papers}}");
    const source = table(`m("${e.target}")`);
    expect(back(e, source, { "/a?n==0": "Nothing" })).toContain("{n, plural, =0 {Nothing} one {# paper} other {# papers}}");
    // "none" showed "[n] papers": rewording "other" alone must not change what 0 shows
    expect(back(e, source, { "/a?n=other": "[n] items" })).toContain("{n, plural, =0 {# papers} one {# paper} other {# items}}");
    expect(back(e, source, { "/a?n=one": "[n] item" })).toContain("{n, plural, one {# item} other {# papers}}");
  });

  it("gives each sentence of a message that isn't translated yet its variant", () => {
    const e = entry("{n, plural, one {# day} other {# days}}", undefined);
    const rows = rowsOf([e], "nl");
    const sentence = (text: string, i: number) => ({ choices: rows[i].choices, text, reworded: true });
    expect(rebuild(e, "icu", [sentence("[n] night", 0), sentence("[n] nights", 1)], "nl-BE")).toEqual({ text: "{n, plural, one {# night} other {# nights}}" });
  });

  it("writes Keycloak's own notation: doubled apostrophes, a Java choice, i18next's values", () => {
    const props = "# ---- Ours\nhi=Hi {0}\nlong=First part \\\n    second part\nlast=End\n";
    const at = (theme: "login" | "account" | "email", path: string, enText: string) =>
      keycloakEntries(theme, "appliance:t/messages_nl.properties", { ours: { en: enText, target: props }, keycloak: { en: [], target: [] } }, []).find((e) => e.path[0] === path)!;
    expect(back(at("login", "hi", "hi=Hello {0}\n"), props, { "/hi": "Good day [0], until five o'clock" })).toBe(props.replace("Hi {0}", "Good day {0}, until five o''clock"));
    expect(back(at("login", "long", "long=Long\n"), props, { "/long": "On one line" })).toBe("# ---- Ours\nhi=Hi {0}\nlong=On one line\nlast=End\n");
    const unit = at("email", "unit", "unit={0,choice,0#minutes|1#minute|1<minutes}\n");
    const added = back({ ...unit, target: "{0, plural, =0 {min} =1 {minute} other {min}}" }, props, { "/unit?0==1": "one minute" });
    expect(added).toBe(`${props}\n${OWN_SECTION}\nunit={0,choice,0#min|1#one minute|1<min}\n`);
    // the next one goes under the same heading
    expect(edit("appliance:t.properties", added, ["x y"], " a\\b")).toEqual({ text: `${added}x\\ y=\\ a\\\\b\n` });
    expect(readProperties(`${added}x\\ y=\\ a\\\\b\n`).at(-1)).toMatchObject({ key: "x y", value: " a\\b" });
    expect(back(at("account", "who", "who='{{ name }}' is here\n"), props, { "/who": "'[name]' has come" })).toContain("\nwho='{{ name }}' has come\n");
  });

  it("writes a JSON file's {name}, its indent kept, and a calendar's name so that YAML reads it", () => {
    const json = '{\n "_about": "x",\n "c": {\n  "d.e": "Phase {n}"\n }\n}\n';
    const e = jsonEntries("installer", "installer", "appliance:i/nl.json", { c: { "d.e": "Step {n}" } }, JSON.parse(json)).find((x) => x.path[0] === "c")!;
    expect(back(e, json, { "/c/d.e": "Nr. [n]" })).toBe(json.replace("Phase {n}", "Nr. {n}"));
    const yaml = "# days\nname:\n  en: Weekdays\n  nl: working days\nworkdays: [mon]\n";
    const day = entry("Weekdays", "working days", { file: "core:p/calendar.yaml", place: "calendar", path: ["name", "nl"] });
    expect(back(day, yaml, { "/name/nl": "Monday to Friday" })).toBe(yaml.replace("working days", "Monday to Friday"));
    expect(back(day, yaml, { "/name/nl": "working days: all" })).toBe(yaml.replace("working days", "'working days: all'"));
    expect(back(day, yaml, { "/name/nl": "No" })).toBe(yaml.replace("working days", "'No'"));
    expect(back(day, "name: {en: Weekdays, nl: working days}\n", { "/name/nl": "every day" })).toContain("change it by hand");
  });

  it("takes the installer's pair by its two keys", () => {
    const json = '{\n  "disk_one": "1 model",\n  "disk_many": "{n} machines"\n}\n';
    const entries = installerEntries("appliance:i/nl.json", { disk_one: "1 model", disk_many: "{n} models" }, JSON.parse(json));
    const rows = rowsOf(entries, "nl");
    const read = readReturned(filled(rows, "nl", { "/disk_many": { wording: "[n] items" }, "/disk_one": { wording: "one piece" } }), "nl", rows);
    expect(apply(read, rows, () => json).get("appliance:i/nl.json")).toBe('{\n  "disk_one": "one piece",\n  "disk_many": "{n} items"\n}\n');
  });

  it("finds every sentence of the chat, the web setup and the backup service in its file, in every language", () => {
    const elsewhere: string[] = [];
    const tables: [string, unknown, unknown][] = [
      ["src/i18n/en.ts", en, en], ["src/i18n/nl.ts", en, nl], ["src/i18n/fr.ts", en, fr],
      ["src/setup/i18n/en.ts", setupEn, setupEn], ["src/setup/i18n/nl.ts", setupEn, setupNl], ["src/setup/i18n/fr.ts", setupEn, setupFr],
      ["src/i18n/backups/nl.ts", backupsNl, backupsNl],
    ];
    for (const [path, source, target] of tables) {
      const spotOf = spotsIn(file(path));
      for (const e of tableEntries("chat", path, source, target, {})) {
        const spot = spotOf(e.path);
        if (spot) expect(spot.value, `${path} ${e.path.join(".")}`).toBe(e.target);
        else if (!(e.path[1] ?? "").startsWith("backup.")) elsewhere.push(`${path.split("/").at(-1)} ${e.path.join(".")}`);
      }
    }
    // a sentence four of the setup's keys share is one constant of its file: changed by hand
    expect(elsewhere).toEqual(LANGS.flatMap((l) => ["errUnexpected", "messageAreas.setup", "messageKinds.refused", "messageKinds.unavailable"].map((k) => `${l}.ts ${k}`)));
  });
});

describe("a workbook that comes back (suveryn-tracker#148)", () => {
  const entries = [
    entry("Sign in", "Log on"), entry("{file} can''t be opened. {why}", "{file} stays shut. {why}", { path: ["b"] }),
    entry("Search: ", "Find: ", { path: ["c"], max: 12 }), entry("Not yet", undefined, { path: ["d"] }),
    entry("{n, plural, =1 {# day} one {# day} other {# days}}", "{n, plural, =1 {# night} other {# nights}}", { path: ["e"] }),
  ];
  const rows = rowsOf(entries, "nl");
  const read = (put: Parameters<typeof filled>[2], record?: [unknown, unknown]) => readReturned(filled(rows, "nl", put, record), "nl", rows);
  const why = (id: string, wording: string) => read({ [id]: { wording } }).refused[0]?.why;

  it("takes an OK and a wording, lists comments, and counts a row left empty as not read", () => {
    const r = read({ "/a": { ok: "X" }, "/c": { wording: "Look:", comment: "Shorter" }, "/b": { comment: "Which file?" } });
    expect(r).toMatchObject({ lang: "nl", by: "notary, Ghent", date: "2027-01-15", unread: 4, refused: [] });
    expect(r.taken.map((t) => [t.row.id, t.wording])).toEqual([["core:t/nl.ts#/a", undefined], ["core:t/nl.ts#/c", "Look: "]]);
    expect(r.comments.map((c) => c.comment)).toEqual(["Which file?", "Shorter"]);
    expect(read({ "/a": { wording: "Log on" } }).taken).toEqual([{ row: rows[0] }]);  // their wording is ours: right as it is
  });

  it("asks again when the English or the wording changed since the export", () => {
    expect(read({ "/a": { ok: "x", source: "Log in" } }).refused[0].why).toContain("the English has changed");
    expect(read({ "/a": { wording: "Enter", current: "Log in" } }).refused[0].why).toContain("the wording has changed");
  });

  it("skips a row it can't take, and says why", () => {
    expect(why("/b", "It stays shut.")).toBe("it leaves out [file], [why]");
    expect(why("/b", "[file] stays shut. [why] [why]")).toBe("it adds [why]");
    expect(why("/b", "[paper] and [file] stays shut. [why]")).toBe("[paper] is no value of this sentence");
    expect(why("/a", "Log {in}")).toBe("it has { or } in it");
    expect(why("/a", "Log\nin")).toBe("it holds a line break");
    expect(why("/c", "Look everywhere:")).toBe("it is 16 characters long, 12 fit");
    expect(why("/a", "Open the share")).toContain("a house rule");
    expect(why("/a", "OK")).toContain("an OK in the wrong place?");
    expect(why("/e?n==1", "one night")).toBeUndefined();         // exactly one: in words is fine
    expect(why("/e?n=other", "nights")).toBe("it leaves out [n]");
    expect(read({ "/a": { ok: "maybe" } }).refused[0].why).toBe('"maybe" in the OK column is no clear yes');
    expect(read({ "/a": { ok: "x", wording: "Enter" } }).refused[0].why).toBe("it has both an OK and another wording");
    expect(read({ "/d": { ok: "x" } }).refused[0].why).toBe("there is no wording yet to agree with");
    const twice = filled(rows, "nl", { "/a": { ok: "x" } });
    twice[1].data.push([...twice[1].data[1]]);
    expect(readReturned(twice, "nl", rows).refused.map((r) => r.why)).toEqual(["its ID is there more than once", "its ID is there more than once"]);
    expect(readReturned(filled(rows, "nl", { "/a": { ok: "x" } }), "nl", rows.slice(1)).refused[0].why).toBe("this sentence no longer exists");
  });

  it("never takes what Excel made of a wording: a date, a number, a yes/no", () => {
    for (const value of [new Date("2027-01-01"), 42, true]) {
      const sheets = filled(rows, "nl", {});
      sheets[1].data[1][sheets[1].data[0].indexOf(WORDS.nl.columns.proposal)] = value;
      expect(readReturned(sheets, "nl", rows)).toMatchObject({ taken: [], refused: [{ why: expect.stringContaining("typed again as text") }] });
    }
  });

  it("finds the cells with an Excel error, which the reader gives as empty", async () => {
    const zip = new JSZip();
    zip.file("xl/worksheets/sheet4.xml", '<row><c r="E5" t="s"><v>1</v></c><c r="F5" s="2" t="e"><f>foo(1)</f><v>#NAME?</v></c></row>');
    expect(await errorCells(await zip.generateAsync({ type: "uint8array" }))).toEqual(["sheet4 F5"]);
  });

  it("refuses only a house rule the wording breaks and the sentence didn't", () => {
    const named = rowsOf([entry("On suveryn-disk", "On suveryn-disk")], "nl");
    const taken = (wording: string) => readReturned(filled(named, "nl", { "/a": { wording } }), "nl", named).taken.length;
    expect([taken("It is on suveryn-disk"), taken("On suveryn-disk, a share")]).toEqual([1, 0]);
  });

  it("names today's sentences the workbook doesn't have, and takes the same workbook twice", () => {
    const cut = filled(rows, "nl", {});
    cut[1].data.splice(1, 1);
    const r = readReturned(cut, "nl", rows);
    expect(r.absent.map((a) => a.id)).toEqual([rows[0].id]);
    expect(reportOf(r)).toContain("## Not in the workbook");
    const after = rowsOf([entry("Sign in", "Enter"), ...entries.slice(1)], "nl");
    expect(readReturned(filled(rows, "nl", { "/a": { wording: "Enter" } }), "nl", after)).toMatchObject({ refused: [], taken: [{ row: after[0] }] });
  });

  it("needs to know who read it and when, as a date or typed day first", () => {
    expect(() => read({}, [null, "15/1/2027"])).toThrow("doesn't say who read it");
    expect(() => read({}, ["notary, Ghent", "January"])).toThrow("no date");
    expect(() => read({}, ["someone@example.org", "15/1/2027"])).toThrow("a role and a place only");
    expect([dayOf("15/1/2027"), dayOf("15-01-2027"), dayOf("2027-01-15"), dayOf(new Date("2027-01-15T00:00:00Z")), dayOf("31/2/2027"), dayOf(3)])
      .toEqual(["2027-01-15", "2027-01-15", "2027-01-15", "2027-01-15", undefined, undefined]);
  });

  it("knows its language by its guide, and refuses a file that isn't one", () => {
    expect(LANGS.map((l) => langOf(filled(rowsOf(entries, l), l, {})))).toEqual([...LANGS]);
    expect(langOf([{ sheet: "Budget", data: [] }])).toBeUndefined();
    const cut = filled(rows, "nl", {});
    cut[1].data = cut[1].data.map((line) => line.slice(0, -1));
    expect(() => readReturned(cut, "nl", rows)).toThrow('has no column "ID"');
  });

  it("moves a sentence it can't write back to the list, every reworded row of it", () => {
    const shared = "const nl = {\n  a: SAME,\n};\nexport default nl;\n";
    const r = read({ "/a": { wording: "Enter" } });
    expect(apply(r, rows, () => shared).size).toBe(0);
    expect([r.taken, r.refused[0].why]).toEqual([[], "it isn't written out in its file: change it by hand"]);
    expect(reportOf(r)).toContain('- **Chat · a**: it isn\'t written out in its file: change it by hand. Their wording: "Enter"');
  });
});

describe("the record of what was read (suveryn-tracker#148)", () => {
  const [row, other] = rowsOf([entry("Sign in", "Log on"), entry("Search", "Find", { path: ["b"] })], "nl");

  it("shows a sentence as read until the English or the wording changes", () => {
    const read = new Map([[row.id, markOf(row)]]);
    const status = (source: string, target: string) => rowsOf([entry(source, target)], "nl", read)[0].status;
    expect([status("Sign in", "Log on"), status("Log in", "Log on"), status("Sign in", "Enter")])
      .toEqual([WORDS.nl.status.reviewed, WORDS.nl.status.changed, WORDS.nl.status.changed]);
  });

  it("keeps each sentence in its last review only", () => {
    const first = recorded(undefined, "notary, Ghent", "2027-01-15", [row, other]);
    const second = JSON.parse(recorded(first, "translator, Liège", "2027-02-01", [row])) as Reviews;
    expect(second.reviews.map((r) => [r.by, Object.keys(r.read)])).toEqual([["notary, Ghent", ["t/nl.ts#/b"]], ["translator, Liège", ["t/nl.ts#/a"]]]);
    const same = JSON.parse(recorded(first, "notary, Ghent", "2027-01-15", [row])) as Reviews;
    expect(same.reviews).toHaveLength(1);
  });
});
