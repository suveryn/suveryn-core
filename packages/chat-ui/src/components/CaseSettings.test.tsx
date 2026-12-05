// @vitest-environment node
/**
 * The ways to a case's settings (board 80; suveryn-tracker#228, #230): the playbook chip stays in a case when no
 * playbook fits its type, and the strictly confidential band says who can change it.
 */
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { Case } from "../api";
import { setLang, TABLES_FOR_TESTS } from "../i18n";
import { caseChanges } from "./CaseMembers";
import { Composer, documentLanguageRow, emptyPlaybookMenu, rowChoice } from "./Composer";
import { ConfidentialBand } from "./ConfidentialBand";

const none = () => {};
const composer = (over: Partial<Parameters<typeof Composer>[0]>) => renderToStaticMarkup(
  <Composer attachments={[]} models={[]} chosenModel={null} onChooseModel={none} thinking={false} onThinking={none} disabledReason={null}
            busy={false} onAttach={none} onRemoveAttachment={none} onSend={none} {...over} />);

describe("the playbook chip", () => {
  setLang("en");
  it("is there in a case with no playbook for its type, once the list is read", () => {
    expect(composer({ caseReference: "TEST-1", caseType: "Estate", playbooks: [], onPlaybook: none })).toContain("Apply a playbook to this case");
  });
  it("waits for the list, and isn't offered outside a case or without a way to start one (an administrator outside it)", () => {
    expect(composer({ caseReference: "TEST-1", playbooks: null, onPlaybook: none })).not.toContain("Apply a playbook to this case");
    expect(composer({ caseReference: null, playbooks: [], onPlaybook: none })).not.toContain("Apply a playbook to this case");
    expect(composer({ caseReference: "TEST-1", playbooks: [] })).not.toContain("Apply a playbook to this case");
  });
});

describe("the strictly confidential band", () => {
  it("gives the manager Change access, and names the manager to everyone else", () => {
    const manager = renderToStaticMarkup(<ConfidentialBand narrow={false} onChangeAccess={none} manager="Test Nora" />);
    expect(manager).toContain("Change access");
    expect(manager).not.toContain("Only Test Nora");
    const member = renderToStaticMarkup(<ConfidentialBand narrow={false} manager="Test Nora" />);
    expect(member).toContain("Only Test Nora, the case manager, can change this.");
    expect(member).not.toContain("Change access");
  });
});

describe("the playbook menu with no playbook for the case's type", () => {
  it("says so in one line, and offers its manager the type, and no one else", () => {
    const m = TABLES_FOR_TESTS.en;
    const manager = emptyPlaybookMenu("Estate", true, m);
    expect(manager.note).toBe("There is no playbook for cases of the type Estate.");
    expect(manager.entries.map((e) => (typeof e === "object" && "label" in e ? e.label : e))).toEqual(["Change the case type"]);
    expect(emptyPlaybookMenu("Estate", false, m)).toEqual({ note: manager.note, entries: [] });
    expect(emptyPlaybookMenu("Huwelijkscontract", true, TABLES_FOR_TESTS.nl).note).toBe("Er is geen playbook voor dossiers van het type Huwelijkscontract.");
  });
});

describe("Save in the case's settings", () => {
  const kase = { id: "c1", reference: "TEST-1", type: "gift", access: "restricted", confidential: true } as Case;
  it("sends only what changed: a new type, the label off, the access", () => {
    expect(caseChanges(kase, { type: "gift", confidential: true, access: "restricted" })).toEqual({});  // a stored type no longer offered, kept
    expect(caseChanges(kase, { type: "sale", confidential: true, access: "restricted" })).toEqual({ type: "sale" });
    expect(caseChanges(kase, { type: "gift", confidential: false, access: "default" })).toEqual({ confidential: false, access: "default" });
  });
});

describe("the case's document language (board 82, suveryn-tracker#288)", () => {
  setLang("en");
  const m = TABLES_FOR_TESTS.en;
  const kase = { id: "c1", reference: "TEST-1", type: "gift", access: "restricted", confidential: false, document_language: null } as Case;
  const same = { type: "gift", confidential: false, access: "restricted" as const };
  it("is sent by Save only when changed, Automatic as auto", () => {
    expect(caseChanges(kase, { ...same, documentLanguage: "auto" })).toEqual({});
    expect(caseChanges(kase, { ...same, documentLanguage: "fr" })).toEqual({ document_language: "fr" });
    expect(caseChanges({ ...kase, document_language: "fr" }, { ...same, documentLanguage: "auto" })).toEqual({ document_language: "auto" });
  });
  it("is the Playbook menu's row for the next run: the case's setting until another is chosen, marked as the case's", () => {
    const row = documentLanguageRow(null, "fr", m);
    expect(row.now).toBe("fr");
    expect(row.entry !== "-" && !("heading" in row.entry) && row.entry.meta).toBe("Français");
    const options = row.entry !== "-" && !("heading" in row.entry) ? row.entry.submenu ?? [] : [];
    expect(options.map((o) => o !== "-" && !("heading" in o) ? [o.id, o.label, o.description ?? ""] : [])).toEqual([
      ["doclang:auto", "Automatic (from the documents)", ""], ["doclang:en", "English", ""], ["doclang:nl", "Nederlands", ""],
      ["doclang:fr", "Français", "The case's setting"]]);
    // the option says what Automatic does; the row's own value stays the short word (board 82, #310)
    const automatic = documentLanguageRow("auto", "fr", m);
    expect(automatic.entry !== "-" && !("heading" in automatic.entry) && automatic.entry.meta).toBe("Automatic");
    expect(automatic.now).toBe("auto");  // Automatic for this run, whatever the case's (#288)
    expect(documentLanguageRow(null, null, m).now).toBe("auto");
  });
  it("holds a choice for the next run only: until a run starts with it or another case opens (the review of #288)", () => {
    expect(rowChoice(null, { choose: "en" })).toBe("en");
    expect(rowChoice("en", { choose: "auto" })).toBe("auto");
    expect(rowChoice("en", "started")).toBeNull();
    expect(rowChoice("en", "case")).toBeNull();
  });
  it("isn't offered in the empty menu of a case no playbook fits (board 80)", () => {
    expect(composer({ caseReference: "TEST-1", caseType: "Estate", playbooks: [], onPlaybook: none })).not.toContain("Document language");
  });
});
