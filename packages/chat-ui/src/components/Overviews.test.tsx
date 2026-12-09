// @vitest-environment node
/**
 * The Documents overview names who added each document: the signed-in person, a member of the case,
 * or a deleted account, whose name the case keeps (round 2, finding 5).
 */
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { CaseOverview } from "../api";
import { CasesOverview, DocumentsOverview } from "./Overviews";
import type { AllDocument } from "./Sidebar";

const doc = (over: Partial<AllDocument>): AllDocument => ({
  id: "d1", filename: "deed.pdf", pages: 4, ocr_pages: 0, status: "ok", warnings: [], created_at: "2026-10-01T10:00:00Z",
  origin: "uploaded", uploaded_by: "alice", source: true, provenance: null, case_id: "c1", ...over,
});
const kase = { id: "c1", reference: "TEST-1", name: "A fictional sale", state: "open", my_role: "manager",
  members: [{ user: "bob", username: "test-bob", name: "Test Bob", role: "contributor" }], last_activity_at: null, last_activity_by: "" } as unknown as CaseOverview;
const none = () => {};

// The Cases overview reads the offered case types from a store the server fills: none here, and nothing asked.
vi.mock("../lib/caseTypes", async (original) => ({
  ...(await original<typeof import("../lib/caseTypes")>()), useCaseTypes: () => [], useCaseTypesFailure: () => null,
}));

describe("the Documents overview", () => {
  it("names a member, and a deleted account by the name the case keeps", () => {
    const html = renderToStaticMarkup(
      <DocumentsOverview documents={[doc({ id: "d1", uploaded_by: "bob" }), doc({ id: "d2", filename: "attest.pdf", uploaded_by: "dirk" })]}
                         jobs={[]} jobsCase={null} cases={[kase]} me={{ username: "test-alice", name: "Test Alice", sub: "alice", admin: false, office_wide: false, cases_keep: "manual", avatar: null, account_url: null, office_name: null,
  admin_console_url: null, language: null }}
                         departed={{ dirk: "Test Dirk" }} onOpen={none} onDelete={none} onUseAsSource={none} onDownload={none} onUpload={none} />);
    expect(html).toContain("Test Bob");
    expect(html).toContain("Test Dirk");
  });
});

describe("the Cases overview", () => {
  it("counts a case's documents to check as the Documents overview shows them (suveryn-tracker#315)", () => {
    const ai = { kind: "warning" as const, code: "document.instruction_like_text", params: { page: 4 }, detail: "" };
    const recovered = { kind: "warning" as const, code: "document.text_recovered", params: { page: 2 }, detail: "" };
    const cases = (documents: AllDocument[]) => renderToStaticMarkup(
      <CasesOverview cases={[{ ...kase, updated_at: "2026-10-01T10:00:00Z", last_activity_at: "2026-10-01T10:00:00Z" }]} documents={documents} conversations={[]} onOpen={none} onPin={none} onNew={none}
                     onAction={none} onShowDocuments={none} onShowConversations={none} />);
    // it read "Open": the count went by the server's status alone, and left out text addressed to an AI
    expect(cases([doc({ id: "d1", warnings: [ai] }), doc({ id: "d2" })])).toContain("Open · 1 document to check");
    expect(cases([doc({ id: "d1", warnings: [ai] }), doc({ id: "d2", status: "needs_review" })])).toContain("Open · 2 documents to check");
    expect(cases([doc({ id: "d1", warnings: [recovered] })])).not.toContain("to check");  // recovered text is a note (#93)
    // what the Documents overview shows as "Not a source" isn't counted: sūveryn's own output, an upload waiting for a choice
    expect(cases([doc({ id: "d1", status: "needs_review", origin: "answer", source: false }),
                  doc({ id: "d2", status: "needs_review", provenance: { noticed: { ref: "A-1", kind: "answer", line: "…" } } })])).not.toContain("to check");
    expect(cases([doc({ id: "d1", status: "needs_review", case_id: "another-case" })])).not.toContain("to check");  // its own documents only
  });
});
