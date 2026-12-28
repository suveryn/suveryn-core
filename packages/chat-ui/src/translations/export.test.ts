import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { backupMessages as backupsEn } from "../i18n/backups/en";
import { backupMessages as backupsNl } from "../i18n/backups/nl";
import en from "../i18n/en";
import fr from "../i18n/fr";
import nl from "../i18n/nl";
import { notes } from "../i18n/notes";
import { copyProblems, strings } from "../i18n/rules";
import setupEn from "../setup/i18n/en";
import setupNl from "../setup/i18n/nl";
import { notes as setupNotes } from "../setup/i18n/notes";
import tabRules from "./tabs.json";
import wordsEn from "./words/en.json";
import wordsFr from "./words/fr.json";
import wordsNl from "./words/nl.json";
import {
  calendarEntries, chatTab, choiceAsPlural, flatten, installerEntries, jsonEntries, keycloakEntries, noteOf, packEntries, readProperties,
  tableEntries, templateKeys, type Shared,
} from "./sources";
import { RECORD, rowId, rowsOf, sheetsOf, variantLabel } from "./workbook";

const CORE = new URL("../../../../", import.meta.url);
const text = (path: string) => readFileSync(new URL(path, CORE), "utf8");
const json = (path: string) => JSON.parse(text(path));
const CHAT = "core:packages/chat-ui/src/i18n/nl.ts";
const BACKUPS = "core:packages/chat-ui/src/i18n/backups/nl.ts";
const shared: Shared[] = [{ file: BACKUPS, under: ["messages"], en: backupsEn, target: backupsNl }];

describe("the review workbook's sources (suveryn-tracker#148)", () => {
  it("reads every sentence of the chat's table, a message by its text, with its note and its length limit", () => {
    const entries = tableEntries("chat", CHAT, en, nl, notes, shared);
    expect(entries.length).toBe(flatten(en).length + flatten(nl).filter(([p]) => !flatten(en).some(([q]) => q.join("\0") === p.join("\0"))).length);
    expect(new Set(entries.map((e) => `${e.file}#${JSON.stringify(e.path)}`)).size).toBe(entries.length);
    const late = entries.find((e) => e.path.join(".") === "runLateDocuments");
    expect(late?.source).toContain("{again, select,");
    expect(late?.note).toBe(noteOf(notes, ["runLateDocuments"]).note);
    expect(late?.note).not.toBe("");
    // a whole table's note holds for each of its entries; a key with a dot in it stays one segment
    expect(entries.find((e) => e.path[0] === "messages" && e.path[1] === "answer.empty")).toMatchObject({ file: CHAT, note: noteOf(notes, ["messages"]).note });
  });

  it("reads the backup service's words by their own file, and a sentence the web setup words its own way as the setup's", () => {
    const chat = tableEntries("chat", CHAT, en, nl, notes, shared);
    expect(chat.find((e) => e.path.join("/") === "backup.busy")).toMatchObject({ file: BACKUPS, tab: "admin", target: backupsNl["backup.busy"] });
    expect(chat.some((e) => e.file === CHAT && e.path.join("/") === "messages/backup.busy")).toBe(false);
    const setup = tableEntries("setup", "core:packages/chat-ui/src/setup/i18n/nl.ts", setupEn, setupNl, setupNotes,
                               [{ ...shared[0], file: BACKUPS }]);
    expect(setup.find((e) => e.path.join("/") === "messages/backup.not_a_key")?.file).toBe("core:packages/chat-ui/src/setup/i18n/nl.ts");
    expect(setup.find((e) => e.path.join("/") === "backup.busy")?.file).toBe(BACKUPS);
  });

  it("reads a sentence only the reviewed language has, with no English", () => {
    const entries = tableEntries("chat", CHAT, { a: "One" }, { a: "Eén", extra: "Alleen hier" }, {});
    expect(entries.map((e) => [e.path.join("."), e.source, e.target])).toEqual([["a", "One", "Eén"], ["extra", "", "Alleen hier"]]);
    expect(rowsOf(entries, "nl")[1]).toMatchObject({ status: "Alleen in het Nederlands", source: "" });
    expect(jsonEntries("installer", "installer", "f", { a: "A" }, { a: "A'", b: "B" }).map((e) => e.path[0])).toEqual(["a", "b"]);
  });

  it("puts each chat entry in a tab: by its name, its start, a code's sentence by its code, else the chat screens", () => {
    expect([chatTab(["runPaused"]), chatTab(["pbReviewIntro"]), chatTab(["backupAttention", "stale"]), chatTab(["statusOverview"]),
            chatTab(["statusSearching"]), chatTab(["askPlaceholder"]), chatTab(["collapseSidebar"]), chatTab(["colPin"]),
            chatTab(["messages", "backup.busy"]), chatTab(["messages", "answer.empty"])])
      .toEqual(["conversation", "conversation", "admin", "admin", "chat", "chat", "chat", "chat", "admin", "chat"]);
    expect(tableEntries("chat", CHAT, en, nl, notes).every((e) => tabRules.tabs.includes(e.tab))).toBe(true);
  });

  it("reads a pack's text file, its calendar and the gateway's words, leaving out what is about the file", () => {
    const pack = packEntries("core:p/be_notary/text/nl.json", json("packages/playbooks/src/suveryn_playbooks/be_notary/text/en.json"),
                             json("packages/playbooks/src/suveryn_playbooks/be_notary/text/nl.json"));
    expect(pack.find((e) => e.shown === "deed-intake.labels.sellers")).toMatchObject({ source: "Seller(s)", tab: "playbooks", note: expect.stringContaining("A fact's label") });
    expect(pack.every((e) => e.note !== "")).toBe(true);
    const gateway = jsonEntries("conversation", "gateway", "core:g/nl.json", json("packages/api-gateway/src/suveryn_api_gateway/lang/en.json"),
                                json("packages/api-gateway/src/suveryn_api_gateway/lang/nl.json"));
    expect(gateway.map((e) => e.path[0])).not.toContain("_about");
    expect(gateway[0].note).toContain("playbook summary");
    expect(calendarEntries("core:c.yaml", text("packages/playbooks/src/suveryn_playbooks/be_notary/calendar.yaml"), "nl"))
      .toEqual([expect.objectContaining({ place: "calendar", path: ["name", "nl"], source: "Monday to Friday, Belgian public holidays",
                                          target: "maandag tot vrijdag, Belgische feestdagen" })]);
    expect(calendarEntries("c", "name: {en: Weekdays, nl: 'weekdagen'}\nworkdays: [mon]\n", "nl").map((e) => [e.source, e.target])).toEqual([["Weekdays", "weekdagen"]]);
    expect(calendarEntries("c", "workdays: [mon]\n", "nl")).toEqual([]);
  });

  it("reads Keycloak's .properties: sections as notes, continued lines, escapes", () => {
    const props = "# Theme, English\n# ---- Sūveryn strings\nsuverynTagline=AI for work that can''t leave the premises.\n" +
                  "long=First part \\\n    second part\nesc=Caf\\u00e9 \\= ok\n! another comment\nkey\\:colon : value\n";
    expect(readProperties(props)).toEqual([
      { key: "suverynTagline", value: "AI for work that can''t leave the premises.", section: "Sūveryn strings" },
      { key: "long", value: "First part second part", section: "Sūveryn strings" },
      { key: "esc", value: "Café = ok", section: "Sūveryn strings" },
      { key: "key:colon", value: "value", section: "Sūveryn strings" },
    ]);
  });

  it("reads the theme's sentences and Keycloak's own that the pages show, each by the theme's file", () => {
    const entries = keycloakEntries("login", "appliance:t/messages_nl.properties", {
      ours: { en: "# ---- Ours\nsuverynTagline=AI for work\ndoLogIn=Sign in\n", target: "suverynTagline=AI for work\nonlyDutch=Alleen hier\n" },
      keycloak: { en: ["doLogIn=Log In\nusername=Username\nunused=Never shown\n"], target: ["doLogIn=Inloggen\nusername=Gebruikersnaam\n"] },
    }, ["username", "doLogIn", "absent"]);
    expect(entries.map((e) => [e.path[0], e.source, e.target, e.keycloak ?? false])).toEqual([
      ["suverynTagline", "AI for work", "AI for work", false],
      ["doLogIn", "Sign in", "Inloggen", true],          // our English, Keycloak's Dutch: a correction goes into our theme
      ["onlyDutch", "", "Alleen hier", false],
      ["username", "Username", "Gebruikersnaam", true],
    ]);
    expect(entries[0].note).toMatch(/^Ours\. On Keycloak's pages/);
    expect(entries[1].note).toContain("Keycloak's own wording");
    expect(rowsOf(entries, "nl")[3]).toMatchObject({ where: "Aanmeldpagina (Keycloak) · username", id: "appliance:t/messages_nl.properties#/username" });
    // a key the realm switches off is left out, ours too
    expect(keycloakEntries("login", "f", { ours: { en: "orgName=Org\nok=OK\n" }, keycloak: { en: [], target: [] } }, [], (k) => k.startsWith("org"))
      .map((e) => e.path[0])).toEqual(["ok"]);
  });

  it("reads the account console's text as i18next's: values as [name], quotes as shown, a plural by its key", () => {
    const account = keycloakEntries("account", "f", { ours: { en: "" }, keycloak: {
      en: ["hi=Hello {{name}}\nshort='{{0}}' must have at least {{1}}.\nshared_one=<0>{{name}}</0> has it\nshared_other=<0>{{count}}</0> people have it\n"],
      target: ["hi=Hallo {{name}}\nshort='{{0}}' moet minstens {{1}} hebben.\n"] } }, null);
    expect(rowsOf(account, "nl").map((r) => [r.source, r.current, r.variant, r.id])).toEqual([
      ["Hello [name]", "Hallo [name]", "", "f#/hi"],
      ["'[0]' must have at least [1].", "'[0]' moet minstens [1] hebben.", "", "f#/short"],
      ["<0>[name]</0> has it", "", "count = 1", "f#/shared_one"],
      ["<0>[count]</0> people have it", "", "count = 2", "f#/shared_other"],
    ]);
    expect(account[2].note).toContain("<0>…</0> marks words");
  });

  it("reads a Java choice as a plural, so each of its cases is a row", () => {
    expect(choiceAsPlural("{0,choice,0#minutes|1#minute|1<minutes}")).toBe("{0, plural, =0 {minutes} =1 {minute} other {minutes}}");
    expect(choiceAsPlural("in {0,choice,1#one day|2#days}")).toBe("in {0, plural, =1 {one day} =2 {days} other {days}}");
    expect(choiceAsPlural("{0,choice,1<x|2#y}")).toBe("{0,choice,1<x|2#y}");  // another shape: as it is
    const email = keycloakEntries("email", "f", { ours: { en: "" }, keycloak: { en: ["unit={0,choice,0#minutes|1#minute|1<minutes}\n"], target: [] } }, null);
    expect(rowsOf(email, "nl").map((r) => [r.variant, r.source])).toEqual([["0 = 0", "minutes"], ["0 = 1", "minute"], ["0 = 2", "minutes"]]);
  });

  it("finds the message keys a template uses and the templates it brings in", () => {
    expect(templateKeys('<#import "field.ftl" as f>${msg("doLogIn")} ${kcSanitize(msg(\'emailInstruction\'))} ${advancedMsg("x-y")} ${msg("loginTotp." + t)} <@buttons.button label="doSubmit"/>'))
      .toEqual({ keys: ["doLogIn", "emailInstruction", "x-y", "doSubmit"], uses: ["field.ftl"] });
  });

  it("shows the installer's one plural pair as two variants of one sentence, each with its file's key as ID", () => {
    const enText = { _about: "The installer's words.", c3_disk_one: "1 model", c3_disk_many: "{n} models", c3_choose_one: "Choose one" };
    const rows = rowsOf(installerEntries("appliance:i/nl.json", enText, { c3_disk_one: "1 model", c3_disk_many: "{n} modellen" }), "nl");
    expect(rows.map((r) => [r.id, r.variant, r.current])).toEqual([
      ["appliance:i/nl.json#/c3_disk_one", "n = 1", "1 model"], ["appliance:i/nl.json#/c3_disk_many", "n = 2", "[n] modellen"],
      ["appliance:i/nl.json#/c3_choose_one", "", ""]]);
  });
});

describe("the review workbook (suveryn-tracker#148)", () => {
  const chat = rowsOf(tableEntries("chat", CHAT, en, nl, notes, shared), "nl");

  it("has a row per variant, none with the notation left, and a unique ID each, by file and key", () => {
    expect(new Set(chat.map((r) => r.id)).size).toBe(chat.length);
    expect(chat.filter((r) => /[{}]/.test(r.source) || /[{}]/.test(r.current))).toEqual([]);
    const late = chat.filter((r) => r.id.startsWith(`${CHAT}#/runLateDocuments?`));
    expect(late.map((r) => r.variant)).toEqual(["again: true · count = 1", "again: true · count = 2", "again: other · count = 1", "again: other · count = 2"]);
    expect(late.map((r) => r.id)).toContain(`${CHAT}#/runLateDocuments?again=true&count=one`);
    expect(late.every((r) => r.source.includes("[documents]") && r.current.includes("[documents]"))).toBe(true);
    expect(chat.find((r) => r.id === `${CHAT}#/messages/answer.empty`)).toBeDefined();
  });

  it("writes an ID's key as a JSON Pointer, its notation's own characters escaped", () => {
    expect(rowId("core:f.ts", ["a/b", "c~d", "e f#g"], [{ name: "n", key: "=0", plural: true }])).toBe("core:f.ts#/a~1b/c~0d/e%20f%23g?n==0");
  });

  it("gives a value's note with its sentence", () => {
    const why = chat.find((r) => r.id === `${CHAT}#/backupsUnreadable`);
    expect(why?.note).toContain("[why]: A whole sentence");
  });

  it("reads French plurals in French forms: 'many' in the 'other' row when neither message has it", () => {
    const million = new Intl.NumberFormat("fr-BE").format(1000000);  // with French's own space between the groups
    const frRows = rowsOf(tableEntries("chat", "core:packages/chat-ui/src/i18n/fr.ts", en, fr, notes), "fr");
    expect(frRows.find((r) => r.id.endsWith("#/askAboutCount?n==0"))).toMatchObject({ variant: "n = 0", current: "1 document" });
    expect(frRows.find((r) => r.id.endsWith("#/askAboutCount?n=other"))?.variant).toBe(`n = 2, ${million}`);
    expect(variantLabel([{ name: "n", key: "many", plural: true, numbers: [1000000] }], "fr")).toBe(`n = ${million}`);
  });

  it("is a guide with the reviewer's record, then the tabs in #121's order, each with its header row frozen", () => {
    const rows = [...rowsOf(tableEntries("setup", "core:s/nl.ts", setupEn, setupNl, setupNotes), "nl"), ...chat];
    const sheets = sheetsOf(rows, "nl", "13 december 2026");
    expect(sheets.map((s) => s.sheet)).toEqual(["Hoe u dit bestand gebruikt", "2 Playbookgesprek", "3 Chatschermen", "5 Webinstallatie", "7 Beheer en back-ups"]);
    const cell = (ref: string) => sheets[0].data[Number(ref.slice(1)) - 1][ref.charCodeAt(0) - 65];
    expect([cell("A3").value, cell("A4").value]).toEqual([wordsNl.record.role, wordsNl.record.date]);
    expect([cell(RECORD.role).value, cell(RECORD.date).value]).toEqual([null, null]);
    expect(sheets[0].data.some((r) => String(r[0]?.value).includes("geëxporteerd op 13 december 2026"))).toBe(true);
    expect(sheets[1].data[0].map((c) => c.value)).toEqual(["Waar", "Engels", "Variant", "Nu", "Akkoord", "Uw voorstel", "Opmerking", "Toelichting", "Max.", "Status", "ID"]);
    expect(sheets.slice(1).reduce((n, s) => n + s.data.length - 1, 0)).toBe(rows.length);
  });

  it("reviews the English too, with no 'Now'", () => {
    const rows = rowsOf(tableEntries("chat", "core:packages/chat-ui/src/i18n/en.ts", en, en, notes), "en");
    expect(rows.every((r) => r.current === r.source && r.status === "Not reviewed yet")).toBe(true);
    const sheets = sheetsOf(rows, "en", "13 December 2026");
    expect(sheets[1].data[0].map((c) => c.value)).toEqual(["Where", "English", "Variant", "OK", "Your wording", "Comment", "Note", "Max.", "Status", "ID"]);
    expect(sheets[1].data[1]).toHaveLength(10);
  });

  it("has its own words in each language, by the same keys, under the product's rules and Excel's sheet names", () => {
    const keys = (w: object) => strings(w).map(([p]) => p).filter((p) => !p.startsWith("_about"));
    expect(keys(wordsNl)).toEqual(keys(wordsEn));
    expect(keys(wordsFr)).toEqual(keys(wordsEn));
    for (const [lang, w] of [["en", wordsEn], ["nl", wordsNl], ["fr", wordsFr]] as const) {
      const { _about: _, ...own } = w;
      expect(copyProblems(lang, strings(own)), lang).toEqual([]);
      for (const name of Object.values(w.tabs)) expect(name.length <= 31 && !/[[\]:*?/\\]/.test(name), name).toBe(true);
    }
  });
});
