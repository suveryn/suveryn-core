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
import { afterName } from "./UsageView";

// the remembered download format is the browser's: a server rendering has none to read
vi.mock("../lib/downloadFormat", async (real) => ({ ...(await real<object>()), useFormat: (kind: string) => (kind === "answer" ? "docx" : "xlsx") }));

setLang("en");
const m = TABLES_FOR_TESTS.en;
const file = (over: Partial<Attachment>): Attachment => ({ key: over.filename ?? "k", filename: "deed.pdf", status: "ready", ...over });
const FAILED = file({ filename: "scan.pdf", status: "failed", failure: { kind: "refused", code: "document.password_protected", params: {} } });
const CHECK = file({ filename: "title.pdf", status: "needs_review", reviewPages: [2], reviewKind: "page_coverage_low" });
const READING = file({ filename: "plan.pdf", status: "processing" });

describe("a sent question's attachments", () => {
  it("say why a file failed or needs a check in a line each, and nothing for one that read well or is still being read", () => {
    const notes = attachmentNotes([file({}), FAILED, CHECK, READING], m);
    expect(notes.map((n) => [n.kind, n.text])).toEqual([
      ["failed", "scan.pdf couldn't be read. It is protected with a password."],
      ["check", expect.stringMatching(/^title\.pdf: .*page 2.*original\.$/)],
    ]);
  });
  it("a file the server lost track of says so, after its name", () => {
    expect(attachmentNotes([file({ filename: "lost.pdf", status: "failed", lost: true })], m)[0].text).toBe(`lost.pdf: ${m.uploadLost}`);
  });
  it("the chip of such a file shows its icon and name only; a file being read keeps its word; no chip carries more than its name in a tooltip", () => {
    const turn: UserTurn = { id: "t1", role: "user", text: "What does it say?", attachments: [FAILED, CHECK, READING] };
    const html = renderToStaticMarkup(<UserMessage turn={turn} />);
    expect(html.match(/class="attachment-note"/g)).toHaveLength(2);
    expect(html).toContain("lucide-circle-alert");
    expect(html).not.toContain(m.couldntBeRead);                        // the short word on the failed chip
    expect(html).not.toContain("Ready · check");                        // and on the one to check
    expect(html.match(/class="chip-status"/g)).toHaveLength(1);         // only the file still being read
    expect([...html.matchAll(/class="chip-attachment" title="([^"]*)"/g)].map((x) => x[1])).toEqual(["scan.pdf", "title.pdf", "plan.pdf"]);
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
    expect(html).toContain("Saved to case TEST-1 as <strong>Price.docx</strong>");
    expect(html).toContain("It doesn&#x27;t count as a source.");
  });
});
