/**
 * suveryn-tracker#159: what a newer server may send that this page doesn't know (an event's kind, a state, a part) is
 * shown in neutral words, in the reader's language: never its raw word, nothing, or another value's words. That every
 * value the page knows has words is checked at build time (the word tables are typed against the generated lists).
 */
import { describe, expect, it } from "vitest";
import { TABLES_FOR_TESTS } from "../i18n";
import { setLang } from "../i18n/languages";
import { statusText } from "./status";
import { someWords } from "../test/run";
import { eventText, playbookTurnText, type TurnMeta } from "./runTurns";
import { originText } from "./origin";
import { clipboardText } from "./references";
import { eventParts, roleLabel } from "../components/CaseMembers";
import { accountEventText } from "../components/AdminUsers";
import { keepPeriodLabel } from "../components/CaseDialogs";
import { checkNote, computedHow, statusLabel, stepLabel } from "../components/RunConversation";
import { cardForStored } from "./uploads";
import { readTurns } from "./conversations";
import { noticedTitleOf } from "./origin";
import { usageKindLabel } from "../components/UsageView";
import type { AnswerTurn, CheckOut, EventDetail, QuestionTurn, TermComputed, UnreadableTurn } from "../generated/gateway";
import type { AccountEvent, CaseEvent, FailureReference, RunSummary, StoredDocument, StreamStatus } from "../api";

const newer = <T,>(value: string) => value as unknown as T;  // a value a newer server sends
const en = TABLES_FOR_TESTS.en;

describe("a value this version doesn't know", () => {
  it("is a neutral line in a case's access log, never the raw word", () => {
    const e = { action: newer<CaseEvent["action"]>("case_archived"), detail: {} } as CaseEvent;
    const line = eventParts(e, en, "Ines").join("");
    expect(line).toBe("Ines did something this version can't show");
    expect(line).not.toContain("case_archived");
  });

  it("is neutral words in the account log, not nothing", () => {
    const e = { kind: newer<AccountEvent["kind"]>("passkey_added"), by: null, reason: null } as unknown as AccountEvent;
    expect(accountEventText(e, en)).toBe("Not known to this version");
    const failed = { kind: "sign_in_failed", by: null, reason: newer<AccountEvent["reason"]>("expired") } as unknown as AccountEvent;
    expect(String((accountEventText(failed, en) as { props: { children: unknown[] } }).props.children.at(-1))).toBe("Failed");
  });

  it("is a neutral line in a run's thread, never another event's words", () => {
    const meta = { kind: newer<TurnMeta["kind"]>("handed_on") } as TurnMeta;
    expect(eventText(meta, "Ines", "10:58", en)).toBe("Ines did something this version can't show · 10:58");
    expect(eventText(meta, "Ines", "10:58", en)).not.toMatch(/Cancelled/);
    expect(playbookTurnText(meta, en, someWords({ title: "Akte-intake", labels: {} }))).toBe("A step of the playbook that this version can't show.");
  });

  it("keeps the waiting indicator saying something", () => {
    expect(statusText({ step: newer<StreamStatus["step"]>("reranking") } as StreamStatus)).toBe("Working…");
  });

  it("is neutral words for a part, a role, a run's state and step, a keep period and what made a document", () => {
    expect(clipboardText({ ref: "7F3K-92QD", at: "2026-12-04T10:00:00Z", part: newer<FailureReference["part"]>("printer"),
                           code: "system.internal" } as FailureReference, en, "Europe/Brussels")).toContain("Not known to this version");
    expect(roleLabel("auditor", en)).toBe("Not known to this version");
    expect(roleLabel(null, en)).toBe("");
    expect(statusLabel(newer<RunSummary["status"]>("archived"), en)).toBe("Not known to this version");
    expect(stepLabel({ step: "x", status: "waiting", step_kind: newer<RunSummary["step_kind"]>("sign") }, null, en)).toBe("Not known to this version");
    expect(keepPeriodLabel(newer("10y"), en)).toBe("Not known to this version");
    expect(usageKindLabel("embedding", en)).toBe("Not known to this version");
    expect(usageKindLabel("playbook-step", en)).toBe("Playbook steps");
    expect(keepPeriodLabel("manual", en)).toBeNull();
    const made = { origin: newer<StoredDocument["origin"]>("imported"), source: false, provenance: null } as unknown as StoredDocument;
    expect(originText(made, en)).toEqual({ word: en.originMade, detail: "Not known to this version" });
  });

  it("is said in the reader's language", () => {
    setLang("nl", false);
    try {
      expect(statusText({ step: newer<StreamStatus["step"]>("reranking") } as StreamStatus)).toBe("Bezig…");
    } finally {
      setLang("en", false);
    }
  });

  it("never chooses another value's sentence: an access, a role, the kind of output, a check's result, a term's unit", () => {
    const line = (action: CaseEvent["action"], detail: Partial<EventDetail>) =>
      eventParts({ action, detail } as CaseEvent, en, "Ines").join("");
    expect(line("access_changed", { access: newer("partners") })).toBe("Ines did something this version can't show");
    expect(line("member_added", { role: newer("auditor") })).toBe("Ines did something this version can't show");
    expect(line("member_added", { role: "manager" })).toBe("Ines added a member as manager");
    expect(noticedTitleOf("summary", en)).toBe("Not known to this version");
    expect(checkNote({ status: newer<CheckOut["status"]>("waived"), rule: "", left: "", right: "", missing: [] }, someWords({ title: "x", labels: {} }), en))
      .toBe("Not known to this version");
    const term = { kind: "term", base: "2026-12-04", amount: 3, unit: newer<TermComputed["unit"]>("fortnight"), direction: "after" } as TermComputed;
    expect(computedHow(term, en)).toBe("Not known to this version");
  });

  it("says an account event by whom in a whole sentence", () => {
    const e = { kind: newer<AccountEvent["kind"]>("passkey_added"), by: "Ines", reason: null } as unknown as AccountEvent;
    expect(accountEventText(e, en)).toBe("Ines did something this version can't show");
  });

  it("puts a stored document in a state it doesn't know on To check, rather than taking it as read", () => {
    const d = { id: "d1", filename: "akte.pdf", status: newer<StoredDocument["status"]>("quarantined"), warnings: [], pages: 1 } as unknown as StoredDocument;
    expect(cardForStored(en, d, "k").status).toBe("needs_review");
  });
});

describe("a conversation's turn this version can't read (the founder's \"Grey line\", #159)", () => {
  const at = "2026-12-04T10:00:00Z";
  const question = (seq: number, parent: number | null): QuestionTurn =>
    ({ seq, role: "user", by: "u", at, text: `q${seq}`, kind: "question", parent, document_ids: [], about: [], attached: [], model: null, thinking: false });
  const answer = (seq: number, parent: number, more: Partial<AnswerTurn> = {}): AnswerTurn =>
    ({ seq, role: "assistant", by: "assistant", at, text: `a${seq}`, kind: "answer", parent, outcome: "done", model: null, citations: [],
       calculations: [], warnings: [], support_spans: [], reasoning: "", thought_seconds: null, thinking_cut: false, narrowed_to: null,
       complete: null, busy: false, asked_again: false, finish_reason: "stop", failure: null, ...more });
  const unreadable = (seq: number, role: "user" | "assistant", parent: number | null): UnreadableTurn =>
    ({ seq, role, by: "u", at, text: role === "user" ? `q${seq}` : "unchecked words", kind: "unreadable", parent });

  it("stays in its place, so what came before and after it still shows", () => {
    const read = readTurns([question(1, null), unreadable(2, "assistant", 1), question(3, 2), answer(4, 3)], "c");
    expect(read.map((t) => [t.role, t.text, t.follows])).toEqual([["user", "q1", null], ["assistant", "", "c/1"], ["user", "q3", "c/2"],
                                                                  ["assistant", "a4", "c/3"]]);
    expect(read[1]).toMatchObject({ status: "unreadable", text: "" });
  });

  it("keeps a question's words; an answer's unchecked words are never shown, nor an answer that ended in a way it doesn't know", () => {
    const [q] = readTurns([unreadable(1, "user", null)], "c");
    expect(q).toMatchObject({ role: "user", text: "q1", unreadable: true });
    const [, a] = readTurns([question(1, null), answer(2, 1, { outcome: newer<AnswerTurn["outcome"]>("expired") })], "c");
    expect(a).toMatchObject({ status: "unreadable", text: "" });
  });
});
