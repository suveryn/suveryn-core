/**
 * The references on Status (suveryn-tracker#296): finding one as typed, as the gateway compares it (the shared cases,
 * api-gateway/tests/reference_cases.json), and what Copy puts on the clipboard: the log line, never more.
 */
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import type { FailureReference } from "../api";
import { FailureReferencePart } from "../generated/gateway";
import { tableFor } from "../i18n";
import { asWritten, clipboardText, found, normalised, toAsk } from "./references";

const CASES: { typed: string; normalised: string }[] =
  JSON.parse(readFileSync(new URL("../../../api-gateway/tests/reference_cases.json", import.meta.url), "utf8")).cases;

const ref = (r: Partial<FailureReference> & { ref: string }): FailureReference =>
  ({ at: "2026-12-02T09:21:07Z", part: "answer", code: "system.internal", version: null, request: null, error: null, where: null, ...r });

describe("finding a reference", () => {
  it("compares as the gateway does: case, the dash and spaces don't count", () => {
    expect(CASES.map((c) => normalised(c.typed))).toEqual(CASES.map((c) => c.normalised));
  });

  it("filters as it is typed, from one character, and writes what was typed as a reference", () => {
    const all = [ref({ ref: "7F3K-92QD" }), ref({ ref: "AB2C-3DEF" })];
    expect(found(all, "7f3k92qd").map((r) => r.ref)).toEqual(["7F3K-92QD"]);
    expect(found(all, "7").map((r) => r.ref)).toEqual(["7F3K-92QD"]);
    expect(found(all, "")).toEqual(all);
    expect(found(all, "zzzz")).toEqual([]);
    expect(asWritten("zz9q 4wtx")).toBe("ZZ9Q-4WTX");
  });
});

describe("asking the server for a reference not listed", () => {
  it("asks for a whole one not among those listed, once: a mistyped one is never asked again", () => {
    const listed = [ref({ ref: "7F3K-92QD" })];
    const asked = new Set<string>();
    expect(toAsk("7f3k92q", listed, asked)).toBeNull();           // not whole yet
    expect(toAsk("7f3k-92qd", listed, asked)).toBeNull();         // listed
    expect(toAsk("zz9q 4wtx", listed, asked)).toBe("ZZ9Q4WTX");   // the review of #296: asked once ...
    asked.add("ZZ9Q4WTX");
    expect(toAsk("zz9q4wtx", listed, asked)).toBeNull();          // ... and not again, whatever the server answered
  });
});

describe("what Copy puts on the clipboard", () => {
  it("is the reference with its log line, labelled in the reader's language", () => {
    const text = clipboardText(ref({
      ref: "7F3K-92QD", version: "1.4.2 · core 5743915", request: "POST /v1/conversations/{conversation_id}/questions",
      error: "KeyError", where: "grounding.py:212 cite < chat.py:180 answer",
    }), tableFor("nl"), "Europe/Brussels");  // the appliance's zone, whatever the browser's
    const lines = text.split("\n");
    expect(lines[0]).toBe("Referentie: 7F3K-92QD");
    expect(lines[1]).toMatch(/^Wanneer: .*2026, .*\(Europe\/Brussels\)$/);
    expect(lines.slice(2)).toEqual([
      "Onderdeel: Een vraag beantwoorden",
      "Versie: 1.4.2 · core 5743915",
      "Logboek: POST /v1/conversations/{conversation_id}/questions · KeyError in grounding.py:212 cite < chat.py:180 answer",
    ]);
  });

  it("leaves out what the server doesn't know (a reference handed over before its log line was)", () => {
    const text = clipboardText(ref({ ref: "AB2C-3DEF", part: "backup" }), tableFor("en"), "Europe/Brussels");
    expect(text.split("\n").map((l) => l.split(":")[0])).toEqual(["Reference", "When", "Part"]);
    expect(text).toContain("Part: Backups");
  });

  it("words every part the server can send, in every language", () => {
    for (const lang of ["en", "nl", "fr"] as const) {
      expect(Object.keys(tableFor(lang).referencePart).sort()).toEqual(Object.values(FailureReferencePart).sort());
    }
  });
});
