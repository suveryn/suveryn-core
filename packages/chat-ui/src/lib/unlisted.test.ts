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
import { statusLabel, stepLabel } from "../components/RunConversation";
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
});
