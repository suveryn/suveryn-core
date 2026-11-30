/**
 * Messages are codes (suveryn-tracker#139; docs/design/messages.md): every code of the server's registry has words
 * in every language, and a code this screen doesn't know still gets a sentence in the reader's language.
 */
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { describe, expect, it } from "vitest";
import { TABLES_FOR_TESTS } from "../i18n";
import { Unreachable } from "./gateway";
import { afterRefresh, generalMessage, messageText, problemOf } from "./messages";

const REGISTRY: { areas: string[]; codes: Record<string, { kind: string; params?: Record<string, { type: string }> }> } = JSON.parse(readFileSync(
  new URL("../../../harness/src/suveryn_harness/messages.json", import.meta.url), "utf8"));
const sample = (code: string) => Object.fromEntries(Object.entries(REGISTRY.codes[code].params ?? {})
  .map(([name, p]) => [name, p.type === "number" ? 7 : "7F3K-92QD"]));

// the areas other screens word: the web setup's (src/setup/i18n; screens.test.ts) and the appliance's console's
// (suveryn-appliance's installer-text/<lang>.json; suveryn-tracker#160)
const ELSEWHERE = ["setup", "network", "bundle"];
const here = (code: string) => !ELSEWHERE.includes(code.split(".")[0]);

describe("the server's codes, worded (suveryn-tracker#139)", () => {
  it("has words for every code, area and kind of the registry, in every language, and for no other", () => {
    for (const [lang, m] of Object.entries(TABLES_FOR_TESTS)) {
      expect(Object.keys(m.messages).sort(), lang).toEqual(Object.keys(REGISTRY.codes).filter(here).sort());
      expect(Object.keys(m.messageAreas).sort(), lang).toEqual(REGISTRY.areas.filter((a) => !ELSEWHERE.includes(a)).sort());
      expect(Object.keys(m.messageKinds).sort(), lang).toEqual(["internal", "refused", "unavailable", "warning"]);
      for (const [code, c] of Object.entries(REGISTRY.codes).filter(([code]) => here(code))) {
        for (const params of [sample(code), {}]) {  // with its parameters, and when an older server sends none
          const text = messageText({ kind: c.kind, code, params }, m);
          expect(text, `${lang} ${code}`).toBeTruthy();
          expect(text, `${lang} ${code}`).not.toMatch(/undefined|null|\[object/);
        }
      }
    }
  });

  it("gives an unplanned failure its reference", () => {
    const { en, nl } = TABLES_FOR_TESTS;
    expect(messageText({ kind: "internal", code: "system.internal", params: { ref: "7F3K-92QD" } }, nl)).toMatch(/referentie aan uw beheerder: 7F3K-92QD\.$/);
    expect(messageText({ kind: "internal", code: "system.internal" }, en)).not.toMatch(/reference/);
  });

  it("never shows a sentence with a gap: a code whose value wasn't given gets its words without it", () => {
    const { en } = TABLES_FOR_TESTS;
    expect(messageText({ kind: "refused", code: "upload.too_large", params: { max_mb: 100 } }, en)).toBe("The file is larger than 100 MB.");
    expect(messageText({ kind: "refused", code: "upload.too_large" }, en)).toBe(en.messagesBare["upload.too_large"]);
    expect(messageText({ kind: "refused", code: "upload.archive_files_too_many" }, en)).toBe(en.messageAreas.upload);  // no words without it: its area's
    expect(messageText({ kind: "refused", code: "request.too_many", params: { seconds: 1 } }, en)).toBe("Too many requests. Try again in 1 second.");
  });

  it("words an answer's warning by its own sentence from the registry's values, or one said for a whole list (#157)", () => {
    const { en, nl } = TABLES_FOR_TESTS;
    // a citation's finding takes the registry's values by name, so any screen can say it
    for (const t of [en, nl]) {
      expect(messageText({ kind: "warning", code: "answer.citation_mismatch", params: sample("answer.citation_mismatch") }, t))
        .toBe(t.messages["answer.citation_mismatch"]({ source: 7, item: "7F3K-92QD" }));
    }
    // a passage aimed at an AI with no number to give: the code's words without one
    expect(messageText({ kind: "warning", code: "answer.source_instruction_like", params: {} }, en))
      .toBe(en.messagesBare["answer.source_instruction_like"]);
    // the figures are said once for the whole list, as a document's pages are: the page gives them as one value
    expect(en.messages["answer.figure_unverified"]({ figures: "9 and 10", count: 2 })).toMatch(/^Check 9 and 10:/);
    expect(en.messages["calc.figure_unverified"]({ figures: "7", count: 1 })).toMatch(/^Check 7:/);
  });

  it("words a code it doesn't know by its area, else by its kind, never from the server's English", () => {
    const { nl, fr } = TABLES_FOR_TESTS;
    expect(messageText({ kind: "refused", code: "run.something_new" }, nl)).toBe(nl.messageAreas.run);
    expect(messageText({ kind: "unavailable", code: "run.something_new" }, nl)).toBe(nl.messageKinds.unavailable);  // an area's words say a refusal
    expect(messageText({ kind: "refused", code: "tomorrow.something" }, fr)).toBe(fr.messageKinds.refused);
    expect(messageText({ kind: "internal", code: "tomorrow.broke", params: { ref: "ABCD-2345" } }, fr)).toMatch(/ABCD-2345\.$/);
    expect(messageText({}, fr)).toBe(fr.messageKinds.refused);
  });

  it("takes the gateway's Problem Details, and gives any other answer its status's general code", () => {
    expect(problemOf(409, { type: "urn:suveryn:problem:run.already_going", kind: "refused", code: "run.already_going", params: { run: "r1" }, detail: "English" }))
      .toEqual({ kind: "refused", code: "run.already_going", params: { run: "r1" } });
    expect(problemOf(502, "<html>Bad Gateway</html>")).toEqual(generalMessage(502));
    expect([401, 403, 404, 409, 413, 415, 422, 429, 500, 503].map((s) => generalMessage(s).code)).toEqual(["auth.signed_out", "request.forbidden",
      "request.not_found", "request.conflict", "request.too_large", "request.unsupported", "request.invalid", "request.too_many", "system.internal",
      "system.unavailable"]);
  });
});

// suveryn-tracker#272: a refresh the screen makes by itself never fails in silence. This refuses `.catch(() => {})`,
// `.catch(() => undefined)` and a catch whose comment trusts the connection check to explain a refusal; a refresh
// goes through Chat's `refresh`, or ends in its dialog's own error line. Other empty catches (browser storage, a retry
// asked again next round) are not refused.
const SILENT = /\.catch\(\s*\(\)\s*=>\s*(\{\s*\}|undefined)\s*\)|catch\s*\{\s*\/\*[^*]*health check explains/;
const SRC = new URL("..", import.meta.url).pathname;
const sources = (dir: string): string[] => readdirSync(dir).flatMap((name) => {
  const path = join(dir, name);
  if (name === "node_modules" || name === "generated") return [];
  return statSync(path).isDirectory() ? sources(path) : /\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name) ? [path] : [];
});

describe("a failure", () => {
  it("is never swallowed in silence", () => {
    const silent = sources(SRC).flatMap((f) => readFileSync(f, "utf8").split("\n")
      .map((line, i) => [`${relative(SRC, f)}:${i + 1}`, line] as const))
      .filter(([, line]) => SILENT.test(line)).map(([where]) => where);
    expect(silent, "say it: Chat's refresh, or the dialog's own error line").toEqual([]);
  });
});

describe("the line after a refresh", () => {
  const words = { refreshFailed: ({ why }: { why: string }) => `The screen couldn't be brought up to date. ${why}` };
  const refused = new Error("You can't see this case.");
  const said = words.refreshFailed({ why: refused.message });
  const empty = { shown: null, own: null, failing: [] };
  const up = { shown: said, own: said, failing: ["caseRuns"] };

  it("says a refusal, with the gateway's words", () => {
    expect(afterRefresh(empty, "caseRuns", refused, words)).toEqual(up);
  });
  it("leaves a gateway that can't be reached to the connection check", () => {
    expect(afterRefresh(empty, "runs", new Unreachable("sūveryn can't be reached."), words)).toEqual(empty);
  });
  it("says it once: the same failure again, or another, leaves the line as it stands", () => {
    expect(afterRefresh(up, "caseRuns", refused, words)).toEqual(up);
    expect(afterRefresh(up, "documents", new Error("Something went wrong (7F3K-92QD)."), words))
      .toEqual({ ...up, failing: ["caseRuns", "documents"] });
    const other = { shown: "The case couldn't be pinned.", own: null, failing: [] };
    expect(afterRefresh(other, "runs", refused, words)).toEqual(other);
  });
  it("stays while the refresh that failed still fails, though others work (never flickers)", () => {
    expect(afterRefresh(up, "runs", null, words)).toEqual(up);
  });
  it("goes when every refresh that failed works again, and only its own line", () => {
    expect(afterRefresh(up, "caseRuns", null, words)).toEqual(empty);
    const both = { ...up, failing: ["caseRuns", "documents"] };
    expect(afterRefresh(afterRefresh(both, "caseRuns", null, words), "documents", null, words)).toEqual(empty);
    const other = { shown: "The case couldn't be pinned.", own: said, failing: ["caseRuns"] };
    expect(afterRefresh(other, "caseRuns", null, words)).toEqual({ ...other, own: null, failing: [] });
  });
  it("forgets what failed once the line was cleared, so a read made only once can't hold a later line up", () => {
    const cleared = { shown: null, own: said, failing: ["me"] };  // the person asked a question meanwhile
    const later = afterRefresh(cleared, "documents", refused, words);
    expect(later).toEqual({ shown: said, own: said, failing: ["documents"] });
    expect(afterRefresh(later, "documents", null, words)).toEqual(empty);
  });
});
