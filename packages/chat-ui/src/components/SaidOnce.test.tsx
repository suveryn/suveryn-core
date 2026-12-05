// @vitest-environment node
/**
 * A thing is said once on a screen (docs/design/chat-ui.md §1; suveryn-tracker#311): the line above an answer
 * doesn't repeat the line under its question, and an overview's foot doesn't repeat its head.
 */
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { CaseOverview } from "../api";
import { setLang } from "../i18n";
import type { AssistantTurn } from "../types";
import { AssistantMessage } from "./Messages";
import { DocumentsOverview } from "./Overviews";
import type { AllDocument } from "./Sidebar";

// the remembered download format is the browser's: a server rendering has none to read
vi.mock("../lib/downloadFormat", async (real) => ({ ...(await real<object>()), useFormat: (kind: string) => (kind === "answer" ? "docx" : "xlsx") }));

setLang("en");
const TURN: AssistantTurn = {
  id: "c/2", role: "assistant", status: "done", grounded: true, model: "m",
  text: "The price is EUR 412,500.00 [1].",
  citations: [{ text: "The price is EUR 412,500.00.", source: { document_id: "d1", page: 2, location: "p. 2" } }],
  calculations: [], supportSpans: [], warnings: [],
};
const answer = (askedAbout: string[] | null) => renderToStaticMarkup(
  <AssistantMessage turn={TURN} question="What does it cost?" askedAbout={askedAbout}
                    filenames={new Map([["d1", "deed.pdf"], ["d2", "title.pdf"]])} onSource={() => undefined} />);

describe("the line above an answer", () => {
  it("isn't there when the answer rests on exactly the documents the question chose: the question's line said it", () => {
    expect(answer(["d1"])).not.toContain("Based on");
  });
  it("names what the answer used when that is fewer than the question chose", () => {
    expect(answer(["d1", "d2"])).toContain("Based on deed.pdf");
  });
  it("isn't there for one document when nothing was chosen, as before", () => {
    expect(answer(null)).not.toContain("Based on");
  });
});

const doc = (over: Partial<AllDocument>): AllDocument => ({
  id: "d1", filename: "deed.pdf", pages: 4, ocr_pages: 0, status: "ok", warnings: [], created_at: "2026-10-01T10:00:00Z",
  origin: "uploaded", uploaded_by: "alice", source: true, provenance: null, case_id: "c1", ...over,
});
const kase = { id: "c1", reference: "TEST-1", name: "A fictional sale", state: "open", my_role: "manager",
  members: [], last_activity_at: null, last_activity_by: "" } as unknown as CaseOverview;
const none = () => {};

describe("the Documents overview, nothing filtered", () => {
  const html = renderToStaticMarkup(
    <DocumentsOverview documents={[doc({}), doc({ id: "d2", filename: "Saved answer.docx", origin: "answer", source: false })]}
                       jobs={[]} jobsCase={null} cases={[kase]}
                       me={{ username: "test-alice", name: "Test Alice", sub: "alice", admin: false, office_wide: false, cases_keep: "manual", avatar: null, account_url: null, office_name: "", admin_console_url: null }}
                       departed={{}} onOpen={none} onDelete={none} onUseAsSource={none} onDownload={none} onUpload={none} />);
  it("gives the number of documents in its head only, not again in its foot", () => {
    expect(html).toContain("2 documents in 1 case and your own space");
    expect(html).not.toContain("<span>2 documents</span>");
  });
  it("says that sūveryn's own output is never a source in the legend only, not on the saved answer's row", () => {
    expect(html.match(/never a source/g)).toHaveLength(1);
    expect(html).not.toContain("Not a source");
  });
});
