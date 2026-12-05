// @vitest-environment node
/**
 * The last four texts that lived in a tooltip are on the screen (board 85; suveryn-tracker#313): why a sent
 * attachment failed or needs a check, who is who in Usage, that a saved answer is never a source, and where the
 * appliance's name is changed. Fictional data.
 */
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { setLang, TABLES_FOR_TESTS } from "../i18n";
import type { AssistantTurn, Attachment, UserTurn } from "../types";
import { attachmentNotes } from "./Chips";
import { AssistantMessage, UserMessage } from "./Messages";
import { Review } from "../setup/steps/Review";
import { afterName } from "./UsageView";

// the remembered download format is the browser's: a server rendering has none to read
vi.mock("../lib/downloadFormat", async (real) => ({ ...(await real<object>()), useFormat: (kind: string) => (kind === "answer" ? "docx" : "xlsx") }));

setLang("en");
const m = TABLES_FOR_TESTS.en;
const file = (over: Partial<Attachment>): Attachment => ({ key: over.filename ?? "k", filename: "deed.pdf", status: "ready", ...over });
const CHECK = file({ filename: "title.pdf", status: "needs_review", reviewPages: [2], reviewKind: "page_coverage_low" });

describe("a sent question's attachments", () => {
  it("say why a file needs a check in a line each, and nothing for one that read well", () => {
    const notes = attachmentNotes([file({}), CHECK], m);
    expect(notes.map((n) => n.text)).toEqual([expect.stringMatching(/^title\.pdf: .*page 2.*original\.$/)]);
  });
  it("give the reason the card in the question box gave: what the reading noticed comes first", () => {
    const flagged = file({ filename: "letter.pdf", status: "needs_review", reviewPages: [4], note: "Read. Check this document: it contains text addressed to an AI." });
    expect(attachmentNotes([flagged], m)[0].text).toBe("letter.pdf: Read. Check this document: it contains text addressed to an AI.");
  });
  it("the chip of such a file shows its icon and name only, and no chip carries more than its name in a tooltip", () => {
    const turn: UserTurn = { id: "t1", role: "user", text: "What does it say?", attachments: [file({}), CHECK] };
    const html = renderToStaticMarkup(<UserMessage turn={turn} />);
    expect(html.match(/class="attachment-note"/g)).toHaveLength(1);
    expect(html).toContain("lucide-triangle-alert");
    expect(html).not.toContain("Ready · check");                        // the short word that was on the chip
    expect(html).not.toContain('class="chip-status"');
    expect([...html.matchAll(/class="chip-attachment" title="([^"]*)"/g)].map((x) => x[1])).toEqual(["deed.pdf", "title.pdf"]);
  });
});

describe("who is who in Usage, per user", () => {
  it("adds nothing after a name that is the only one", () => {
    expect(afterName([{ user_id: "11111111-aaaa", name: "Test Mieke", username: "test.mieke" }, { user_id: "22222222-bbbb", name: "Test Jan", username: "test.jan" }], "Unknown user")).toEqual({});
  });
  it("gives two people with the same name their usernames, and an unknown user the first eight characters of the id", () => {
    expect(afterName([
      { user_id: "11111111-aaaa", name: "Test Jan", username: "test.jan" },
      { user_id: "22222222-bbbb", name: "Test Jan", username: "t.jan2" },
      { user_id: "3f2a9c1e-cccc", name: null, username: null },
      { user_id: "44444444-dddd", name: "Test Mieke", username: "test.mieke" },
    ], "Unknown user")).toEqual({ "11111111-aaaa": "test.jan", "22222222-bbbb": "t.jan2", "3f2a9c1e-cccc": "3f2a9c1e" });
  });
  it("two unknown users are told apart by their ids", () => {
    expect(afterName([{ user_id: "3f2a9c1e-cccc" }, { user_id: "9b41e07c-dddd" }], "Unknown user")).toEqual({ "3f2a9c1e-cccc": "3f2a9c1e", "9b41e07c-dddd": "9b41e07c" });
  });
});

describe("Save to case", () => {
  const TURN: AssistantTurn = { id: "c/2", role: "assistant", status: "done", grounded: true, model: "m", text: "The price is EUR 412,500.00 [1].",
    citations: [{ text: "The price is EUR 412,500.00.", source: { document_id: "d1", page: 2, location: "p. 2" } }], calculations: [], supportSpans: [], warnings: [] };
  const none = async () => undefined;
  const shown = (saved: { filename: string } | null) => renderToStaticMarkup(
    <AssistantMessage turn={TURN} question="What does it cost?" filenames={new Map([["d1", "deed.pdf"]])} onSource={() => undefined} caseRef="TEST-1"
                      save={{ caseRef: "TEST-1", saved: saved as never, undoable: true, onSave: none, onOpen: () => undefined, onUndo: none }} />);
  it("is named by what it does, with its case, and by nothing more", () => {
    const html = shown(null);
    expect(html).toContain('aria-label="Save to case TEST-1"');
    expect(html).not.toContain("Never a source");
  });
  it("says after saving that the file doesn't count as a source", () => {
    const html = shown({ filename: "Price.docx" });
    expect(html).toContain("Saved to case TEST-1 as Price.docx. It doesn&#x27;t count as a source.");
  });
});

describe("the web setup's review step", () => {
  it("says where the appliance's name is changed in words on its row, with no tooltip", () => {
    const state = { name: "test-office-01", address: "192.168.1.50/24", answers: {} } as never;
    const html = renderToStaticMarkup(<Review state={state} onBack={() => {}} onEdit={() => {}} onStart={() => {}} headingId="h" />);
    expect(html).toMatch(/class="setup-console-hint"><svg[^>]*>.*?<\/svg> ?Change it on the console<\/span>/);
    expect(html).not.toContain("title=");
  });
});
