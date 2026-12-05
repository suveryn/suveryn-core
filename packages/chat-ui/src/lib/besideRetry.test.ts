/**
 * A failure's sentence beside a control that tries again leaves "try again" to the control (a thing is said once:
 * docs/design/chat-ui.md §1; suveryn-tracker#312). The words are per code and per language, so the table is checked
 * here: which codes have such words, that they don't say it, and that no code that says it was forgotten.
 */
import { describe, expect, it } from "vitest";
import registry from "../../../harness/src/suveryn_harness/messages.json";
import { TABLES_FOR_TESTS } from "../i18n";
import { besideRetry, messageKept, messageText, type Message } from "./messages";

/** How each language tells a person to do it again. */
const SAYS_AGAIN = {
  en: /\b(try|ask|read|do|start)\b[^.;]*\bagain\b|\bretry\b/i,
  nl: /opnieuw|nog eens|nogmaals|probeer/i,
  fr: /réessay|à nouveau|de nouveau|relanc|recommenc|repos(ez|er)/i,
} as const;
/** Codes that offer Try again whose sentence says more than that, and keeps it beside a control. */
const KEPT = new Set([
  "request.too_many",          // how many seconds to wait (without the seconds it has words beside a control)
  "run.answer_unreadable",     // or choose the other model
  "case.deletion_failed", "account.deletion_unfinished",  // shown in a dialog, whose own button deletes again
  "clock.busy", "clock.measurement_too_slow",  // shown in Status's outcome line, with no control beside it
]);
const codes = registry.codes as Record<string, { kind: string; retry?: boolean }>;
const langs = ["en", "nl", "fr"] as const;
const sample = (code: string): Message => ({ kind: codes[code].kind, code, params: { ref: "7F3K-92QD", seconds: 5 } });

describe("a code's words beside a control that tries again", () => {
  it.each(langs)("%s: only for codes that offer Try again, and they don't say it", (lang) => {
    const m = TABLES_FOR_TESTS[lang];
    for (const code of Object.keys(m.messagesBesideRetry)) {
      expect(codes[code]?.retry, code).toBe(true);
      const beside = besideRetry(messageText(sample(code), m), sample(code), m);
      expect(beside, code).not.toMatch(SAYS_AGAIN[lang]);
      expect(beside, code).not.toBe(messageText(sample(code), m));
    }
  });

  it.each(langs)("%s: no code that offers Try again and says it in its sentence was forgotten", (lang) => {
    const m = TABLES_FOR_TESTS[lang];
    const said = Object.keys(m.messages).filter((code) => codes[code]?.retry && SAYS_AGAIN[lang].test(messageText(sample(code), m)));
    const forgotten = said.filter((code) => !(code in m.messagesBesideRetry) && !KEPT.has(code));
    expect(forgotten).toEqual([]);
  });

  it.each(langs)("%s: a code said without a value it needs, and a kind's own sentence, don't say it either", (lang) => {
    const m = TABLES_FOR_TESTS[lang];
    const bare: Message[] = [{ kind: "internal", code: "system.internal", params: {} }, { kind: "refused", code: "request.too_many", params: {} },
      { kind: "unavailable", code: "a.code_of_tomorrow", params: {} }, { kind: "internal", code: "a.code_of_tomorrow", params: {} },
      { kind: "internal", code: "a.code_of_tomorrow", params: { ref: "7F3K-92QD" } }, {}];
    for (const msg of bare) {
      const own = messageText(msg, m);
      if (!SAYS_AGAIN[lang].test(own)) continue;   // a refusal of tomorrow says nothing of trying again
      expect(besideRetry(own, msg, m), JSON.stringify(msg)).not.toMatch(SAYS_AGAIN[lang]);
    }
    expect(besideRetry(messageText({ kind: "internal", code: "system.internal", params: {} }, m), {}, m)).not.toMatch(SAYS_AGAIN[lang]);
  });

  it("the three languages cover the same codes", () => {
    const keys = (lang: (typeof langs)[number]) => Object.keys(TABLES_FOR_TESTS[lang].messagesBesideRetry).sort();
    expect(keys("nl")).toEqual(keys("en"));
    expect(keys("fr")).toEqual(keys("en"));
  });
});

describe("besideRetry", () => {
  const m = TABLES_FOR_TESTS.en;
  const down: Message = { kind: "unavailable", code: "system.database_unavailable", params: {} };
  it("takes the code's own words out of a screen's sentence around them", () => {
    expect(besideRetry("Usage can't be shown right now. The database isn't answering. Try again in a minute.", down, m))
      .toBe("Usage can't be shown right now. The database isn't answering.");
  });
  it("keeps what is more than try again: the reference to pass on", () => {
    const internal: Message = { kind: "internal", code: "system.internal", params: { ref: "7F3K-92QD" } };
    expect(besideRetry(messageText(internal, m), internal, m)).toBe("Something went wrong on the server. If it happens again, give your administrator this reference: 7F3K-92QD.");
  });
  it("leaves a code without such words, and a sentence that isn't the code's, as they are", () => {
    const many: Message = { kind: "refused", code: "request.too_many", params: { seconds: 5 } };
    expect(besideRetry(messageText(many, m), many, m)).toBe("Too many requests. Try again in 5 seconds.");
    expect(besideRetry("The server didn't answer in time.", down, m)).toBe("The server didn't answer in time.");
  });
});

describe("the message a failed answer keeps", () => {
  const down: Message = { kind: "unavailable", code: "model.unavailable", params: {} };
  it("is the gateway's, mid-stream or refused before the stream started; none when the failure carries none", () => {
    expect(messageKept(Object.assign(new Error("x"), { failure: down }))).toEqual(down);   // a StreamFailure
    expect(messageKept(Object.assign(new Error("x"), { problem: down }))).toEqual(down);   // an HttpError
    expect(messageKept(new TypeError("Failed to fetch"))).toBeUndefined();
    expect(messageKept(null)).toBeUndefined();
  });
  it("in nl and fr the words beside a control name too many requests as the code's own do", () => {
    for (const lang of langs) {
      const m = TABLES_FOR_TESTS[lang];
      const many: Message = { kind: "refused", code: "request.too_many", params: {} };
      expect(messageText(many, m).startsWith(besideRetry(messageText(many, m), many, m))).toBe(true);
    }
  });
});
