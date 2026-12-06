// @vitest-environment node
/**
 * A reopened or shared conversation still says which sent files need a check, and why (suveryn-tracker#314): a stored
 * question keeps a file's id only, so the line comes from the document's own reading notes, worded when it is shown,
 * in the reader's language. Fictional data.
 */
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, describe, expect, it } from "vitest";
import type { StoredDocument } from "../api";
import { setLang } from "../i18n";
import { documentLookup, readTurns } from "../lib/conversations";
import type { UserTurn } from "../types";
import { UserMessage } from "./Messages";

const doc = (id: string, filename: string, over: Partial<StoredDocument> = {}): StoredDocument => ({
  id, filename, pages: 4, ocr_pages: 0, status: "ok", warnings: [], created_at: "2026-12-01T10:00:00Z", origin: "uploaded",
  uploaded_by: "test.mieke", source: true, provenance: null, ...over,
});
const DOCS = [
  doc("d-ok", "deed.pdf"),
  doc("d-low", "title.pdf", { status: "needs_review", warnings: [{ kind: "warning", code: "document.page_coverage_low", params: { page: 2 }, detail: "" }] }),
  doc("d-ai", "letter.pdf", { status: "needs_review", warnings: [{ kind: "warning", code: "document.instruction_like_text", params: { page: 1 }, detail: "" }] }),
];
const documentOf = (id: string) => DOCS.find((d) => d.id === id);
/** The question as a reopened conversation reads it from the server: the files by id, their names as the page knows them. */
const reopened = (attached: string[]): UserTurn => readTurns([
  { seq: 1, role: "user", by: "test.mieke", at: "2026-12-01T10:05:00Z", text: "What does it say?", kind: "question", parent: null,
    document_ids: [], about: [], attached, model: null, thinking: false },
], "c1", (id) => documentOf(id)?.filename)[0] as UserTurn;
const shown = (turn: UserTurn) => renderToStaticMarkup(<UserMessage turn={turn} documentOf={documentOf} />);
const notes = (html: string) => [...html.matchAll(/class="attachment-note">.*?<span>(.*?)<\/span>/g)].map((x) => x[1]);

afterAll(() => setLang("en"));

describe("a reopened conversation's sent files (suveryn-tracker#314)", () => {
  it("says which need a check and why, as the question box did; nothing for a file that read well", () => {
    setLang("en");
    const html = shown(reopened(["d-ok", "d-low", "d-ai"]));
    expect(notes(html)).toEqual([
      expect.stringMatching(/^title\.pdf: .*page 2.*original\.$/),
      expect.stringMatching(/^letter\.pdf: .*addressed to an AI/),
    ]);
    expect(html.match(/lucide-triangle-alert/g)).toHaveLength(4);   // two chips, two lines
  });
  it("words it in the reader's language, when it is shown", () => {
    setLang("nl");
    expect(notes(shown(reopened(["d-low"])))[0]).toMatch(/^title\.pdf: .*pagina 2/);
    setLang("fr");
    expect(notes(shown(reopened(["d-low"])))[0]).toMatch(/^title\.pdf : .*page 2/);   // French spaces its colon
    setLang("en");
  });
  it("shows a deleted file as deleted, with no line", () => {
    const html = shown(reopened(["d-gone"]));
    expect(html).toContain("chip-removed");
    expect(notes(html)).toEqual([]);
  });
  it("keeps a question sent from this page as its cards were, whatever the document says now", () => {
    const sent: UserTurn = { id: "t1", role: "user", text: "What does it say?",
                             attachments: [{ key: "k", filename: "title.pdf", status: "needs_review", documentId: "d-ok", reviewPages: [3] }] };
    expect(notes(shown(sent))).toEqual([expect.stringMatching(/^title\.pdf: .*page 3/)]);
  });
  it("looks a document up in the place open first, then in everything the person may see", () => {
    const here = [doc("d-low", "title.pdf")], everywhere = [DOCS[1], DOCS[2]];
    const of = documentLookup(here, everywhere);
    expect(of("d-low")).toBe(here[0]);       // the place open wins
    expect(of("d-ai")).toBe(DOCS[2]);        // a conversation opened from another place
    expect(of("d-gone")).toBeUndefined();
  });
  it("without the documents, draws the file as it was stored: no line rather than a wrong one", () => {
    expect(notes(renderToStaticMarkup(<UserMessage turn={reopened(["d-low"])} />))).toEqual([]);
  });
});
