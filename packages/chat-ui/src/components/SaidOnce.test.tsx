// @vitest-environment node
/**
 * A thing is said once on a screen (docs/design/chat-ui.md §1; suveryn-tracker#311): the line above an answer
 * doesn't repeat the line under its question, an overview's foot doesn't repeat its head, and so on. The texts a
 * person only meets after a click (a changed setting, a search) are read in the browser by `previews:check`
 * (`SAID_ONCE` in scripts/previews-shoot.mjs).
 */
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { CaseOverview } from "../api";
import { setLang } from "../i18n";
import type { AssistantTurn } from "../types";
import { AssistantMessage } from "./Messages";
import { TABLES_FOR_TESTS } from "../i18n";
import { referencesLine } from "./AdminReferences";
import { clockRowOff, saysOwnFigure } from "./AdminStatus";
import { Composer } from "./Composer";
import { ConversationsOverview, DocumentsOverview } from "./Overviews";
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
                       me={{ username: "test-alice", name: "Test Alice", sub: "alice", admin: false, office_wide: false, cases_keep: "manual", avatar: null, account_url: null, office_name: "", admin_console_url: null, language: null }}
                       departed={{}} onOpen={none} onDelete={none} onUseAsSource={none} onDownload={none} onUpload={none} />);
  it("gives the number of documents in its head only, not again in its foot", () => {
    expect(html).toContain("2 documents in 1 case and your own space");
    expect(html).not.toContain("<span>2 documents</span>");
  });
});

const ME = { username: "test-alice", name: "Test Alice", sub: "alice", admin: false, office_wide: false, cases_keep: "manual", avatar: null, account_url: null, office_name: "", admin_console_url: null, language: null } as const;
const foot = (html: string) => html.match(/class="overview-foot"><span>([^<]*)<\/span>/)?.[1];

describe("an overview's foot", () => {
  it("gives no number of rows when nothing is filtered (Conversations; Cases is read in the browser, g07-cases)", () => {
    const conversations = renderToStaticMarkup(<ConversationsOverview conversations={[]} cases={[kase]} me={ME} onOpen={none} onAction={none} onNew={none} />);
    expect(foot(conversations)).toBe("");
  });
  it("gives it when a filter narrowed the list", () => {
    const html = renderToStaticMarkup(
      <DocumentsOverview documents={[doc({}), doc({ id: "d2", filename: "own.pdf", case_id: null })]} jobs={[]} jobsCase={null} cases={[kase]} me={ME}
                         initialCase="c1" departed={{}} onOpen={none} onDelete={none} onUseAsSource={none} onDownload={none} onUpload={none} />);
    expect(foot(html)).toBe("1 document");
  });
});

describe("the line under the question box, in a case", () => {
  const composer = (over: Partial<Parameters<typeof Composer>[0]>) => renderToStaticMarkup(
    <Composer attachments={[]} models={[]} chosenModel={null} onChooseModel={none} thinking={false} onThinking={none} disabledReason={null}
              busy={false} onAttach={none} onRemoveAttachment={none} onSend={none} caseReference="TEST-1" {...over} />);
  const ask = (selected: string[]) => ({ items: [], selected, names: selected.map(() => "deed.pdf"), onChange: none });
  it("says where answers come from when nothing is chosen", () => {
    expect(composer({ askAbout: ask([]) })).toContain("Answers come only from case TEST-1.");
  });
  it("is empty with documents chosen: the chip says what is read", () => {
    const html = composer({ askAbout: ask(["d1"]) });
    expect(html).not.toContain("Answers come only from");
    expect(html).not.toContain("Answers use only");
  });
  it("still says that the chosen documents are gone", () => {
    expect(composer({ askAbout: ask([]), caseNote: "The chosen documents are gone." })).toContain("The chosen documents are gone.");
  });
});

describe("the clock on Status", () => {
  const label = (o: number) => `${Math.round(Math.abs(o) / 1000)} s ${o > 0 ? "ahead" : "behind"}`;
  const check = (over: object) => ({ id: "clock", ok: true, synced: false, offset_ms: 0, ...over }) as Parameters<typeof clockRowOff>[0];
  const pc = (offset_ms: number) => ({ offset_ms }) as Parameters<typeof clockRowOff>[1];
  it("shows this PC's figure in the row when the browsers said on time, and doesn't repeat it under the checks", () => {
    const rowOff = clockRowOff(check({}), pc(-95_000));
    expect(rowOff).toBe(-95_000);
    expect(saysOwnFigure(-95_000, rowOff, label)).toBe(false);
  });
  it("shows the browsers' figure in the row when the check fails, and this PC's own only when it reads differently", () => {
    const rowOff = clockRowOff(check({ ok: false, offset_ms: -95_000 }), pc(-95_400));
    expect(rowOff).toBe(-95_000);
    expect(saysOwnFigure(-95_400, rowOff, label)).toBe(false);   // both read "95 s behind"
    expect(saysOwnFigure(-140_000, rowOff, label)).toBe(true);
  });
  it("gives this PC's figure under the checks when the row shows none", () => {
    expect(saysOwnFigure(-95_000, null, label)).toBe(true);
  });
});

describe("the count over the references", () => {
  const m = TABLES_FOR_TESTS.en;
  it("stays the list's count when a search finds nothing: the table says which reference isn't there", () => {
    expect(referencesLine(true, 0, 3, m)).toBe("3 in the last 30 days.");
    expect(referencesLine(true, 1, 3, m)).toBe("1 of 3 in the last 30 days.");
    expect(referencesLine(false, 3, 3, m)).toBe("3 in the last 30 days.");
  });
});
