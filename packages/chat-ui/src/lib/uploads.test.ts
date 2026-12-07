import { describe, expect, it } from "vitest";
import { HttpError, type Job, type StoredDocument } from "../api";
import en from "../i18n/en";
import fr from "../i18n/fr";
import nl from "../i18n/nl";
import type { Attachment } from "../types";
import { failureText } from "./review";
import { afterCheck, archiveCards, attachmentFromJob, cardForStored, checkJob, checkJobs, documentsChanged, readToChoose, removal, stillReading,
         turnFiles, uploadsToCheck, usedAsSource } from "./uploads";

const job = (id: string, status: Job["status"], extra: Partial<Job> = {}): Job =>
  ({ id, filename: `${id}.pdf`, status, document_id: status === "ready" ? `doc-${id}` : null, error: null, pages: 3,
     warnings: [], ...extra }) as unknown as Job;
const card = (jobId: string, status: Attachment["status"] = "queued"): Attachment => ({ key: jobId, filename: `${jobId}.pdf`, status, jobId });

describe("an upload the server no longer knows (audit of 4 November 2026, finding 2)", () => {
  it("a job the server no longer knows is lost, not asked about for ever", async () => {
    const gone = async (): Promise<Job> => { throw new HttpError("Not found", 404, { kind: "refused", code: "request.not_found" }); };
    expect(await checkJob("a", gone)).toBe("lost");
  });

  it("any other failure is asked again next round, not taken for lost", async () => {
    const starting = async (): Promise<Job> => { throw new HttpError("Starting", 503, { kind: "unavailable", code: "document.unavailable" }); };
    await expect(checkJob("a", starting)).rejects.toThrow("Starting");
    const offline = async (): Promise<Job> => { throw new TypeError("Failed to fetch"); };
    expect((await checkJobs(["a"], offline)).size).toBe(0);
  });

  it("a round of checks: read, still waiting, lost, and one that couldn't be asked", async () => {
    const answers: Record<string, () => Promise<Job>> = {
      read: async () => job("read", "ready"),
      waiting: async () => job("waiting", "queued"),
      lost: async () => { throw new HttpError("Not found", 404, { kind: "refused", code: "request.not_found" }); },
      flaky: async () => { throw new TypeError("Failed to fetch"); },
    };
    const checked = await checkJobs(Object.keys(answers), (id) => answers[id]());
    expect(checked.get("read")).toMatchObject({ status: "ready" });
    expect(checked.get("waiting")).toMatchObject({ status: "queued" });
    expect(checked.get("lost")).toBe("lost");
    expect(checked.has("flaky")).toBe(false);

    const lost = afterCheck(en, card("lost"), checked);
    expect(lost).toMatchObject({ status: "failed", lost: true });
    expect(lost.failure).toBeUndefined();  // the server said nothing: these are the page's own words
    expect(stillReading(lost)).toBe(false); // so the chat stops asking, and a question no longer waits for it
    expect(afterCheck(en, card("read"), checked)).toMatchObject({ status: "ready", documentId: "doc-read" });
    expect(stillReading(afterCheck(en, card("waiting"), checked))).toBe(true);
    const flaky = card("flaky", "processing");
    expect(afterCheck(en, flaky, checked)).toBe(flaky); // unchanged: asked again next round
  });

  it("the card says the page lost track of it and to add it again if it isn't there, in every language", () => {
    for (const m of [en, nl, fr]) {
      expect(m.uploadLost.length).toBeGreaterThan(20);
      expect("document.lost" in m.messages).toBe(false);  // not in the server's list: the server never says it
    }
    expect(en.uploadLost).toMatch(/lost track.*add it again/);
    // a reading that crashed says so with its reference, as any unplanned failure does
    expect(failureText(en, { kind: "internal", code: "system.internal", params: { ref: "7F3K-92QD" } })).toMatch(/reference: 7F3K-92QD\.$/);
    expect(failureText(en, { kind: "refused", code: "document.password_protected" })).toBe(en.messages["document.password_protected"]);
  });
});

describe("the composer's cards (App.tsx, now lib/uploads.ts)", () => {
  const read = (key: string, extra: Partial<Attachment> = {}): Attachment =>
    ({ key, filename: `${key}.pdf`, status: "ready", documentId: `doc-${key}`, ...extra });

  it("asks about what is still with the server, in a question box", () => {
    const pending = [card("new"), card("sending", "uploading"), read("ready")];
    expect(uploadsToCheck(pending).map((a) => a.key)).toEqual(["new"]);
  });

  it("gives a playbook's turn the files that read, holds it for one still on its way, and keeps the rest in the box (#330)", () => {
    const failed = { key: "pw", filename: "pw.pdf", status: "failed" as const, failure: { kind: "refused" as const, code: "document.password_protected", params: {} } };
    const noticed = read("own", { status: "noticed" });
    const files = [read("ok"), read("check", { status: "needs_review" }), failed, noticed];
    expect(turnFiles(files)).toEqual({ documents: ["doc-ok", "doc-check"], keys: new Set(["ok", "check"]), wait: false });
    expect(turnFiles([...files, card("reading", "processing")]).wait).toBe(true);
    expect(turnFiles([...files, card("sending", "uploading")]).wait).toBe(true);
    expect(turnFiles([failed]).documents).toEqual([]);              // a file that couldn't be read is never sent, and never holds it
    expect(turnFiles([failed]).wait).toBe(false);
  });

  it("reads the documents again once a job finished or was lost, not while all are still waiting", () => {
    expect(documentsChanged(new Map([["a", job("a", "queued")], ["b", job("b", "processing")]]))).toBe(false);
    expect(documentsChanged(new Map([["a", job("a", "queued")], ["b", job("b", "ready")]]))).toBe(true);
    expect(documentsChanged(new Map([["a", job("a", "failed")]]))).toBe(true);
    expect(documentsChanged(new Map([["a", "lost" as const]]))).toBe(true);
    expect(documentsChanged(new Map())).toBe(false);
  });

  it("turns an archive into a card per document, and one per file left out with the reason", () => {
    let n = 0;
    const cards = archiveCards(en, { archive: "dossier.zip", jobs: [job("a", "queued"), job("b", "queued")],
                                     skipped: [{ name: "foto.heic", failure: { kind: "refused", code: "upload.unsupported", params: {} } }] }, () => `k${++n}`);
    expect(cards.map((c) => [c.key, c.filename, c.status])).toEqual([["k1", "a.pdf", "queued"], ["k2", "b.pdf", "queued"], ["k3", "foto.heic", "failed"]]);
    // why, as the registry's code (suveryn-tracker#158), and from which archive
    expect(cards[2]).toMatchObject({ notAdded: true, archive: "dossier.zip", failure: { code: "upload.unsupported" } });
  });

  it("recovered text leaves a card Ready with a quiet line; missing text and text addressed to an AI put it on To check (suveryn-tracker#93)", () => {
    const w = (what: string, page: number) => ({ kind: "warning" as const, code: `document.${what}`, params: { page }, detail: "" });
    // what nearly every real PDF has: it was on To check, and the mark said nothing
    const recovered = attachmentFromJob(en, card("a"), job("a", "ready", { warnings: [w("text_recovered", 2), w("text_layer_recovered", 5)] }));
    expect(recovered).toMatchObject({ status: "ready", reviewPages: [], quietNote: "Some text on pages 2 and 5 was recovered without its layout." });
    expect(recovered.note).toBeUndefined();
    // the server's review decides, and names only the pages where text may be missing; the note is still said
    const missing = attachmentFromJob(en, card("b"), job("b", "needs_review", { warnings: [w("page_coverage_low", 9), w("text_recovered", 2)] }));
    expect(missing).toMatchObject({ status: "needs_review", reviewPages: [9], reviewKind: "page_coverage_low", quietNote: "Some text on page 2 was recovered without its layout." });
    const ai = attachmentFromJob(en, card("c"), job("c", "ready", { warnings: [w("instruction_like_text", 4)] }));
    expect(ai).toMatchObject({ status: "needs_review", reviewPages: [4], note: en.cardNoteAi });
    expect(ai.quietNote).toBeUndefined();
    // a stored document chosen again: the same rule
    const stored = { id: "d1", filename: "akte.pdf", status: "ok", pages: 12 } as unknown as StoredDocument;
    expect(cardForStored(en, { ...stored, warnings: [w("text_recovered", 2)] } as StoredDocument, "k"))
      .toMatchObject({ status: "ready", reviewPages: [], quietNote: "Some text on page 2 was recovered without its layout." });
    expect(cardForStored(en, { ...stored, warnings: [w("instruction_like_text", 4)] } as StoredDocument, "k"))
      .toMatchObject({ status: "needs_review", reviewPages: [4], note: en.cardNoteAi });
  });

  it("attaches a stored document as read, on 'To check' when it needs review", () => {
    const doc = { id: "d1", filename: "akte.pdf", status: "ok", warnings: [], pages: 12 } as unknown as StoredDocument;
    expect(cardForStored(en, doc, "k")).toMatchObject({ key: "k", filename: "akte.pdf", documentId: "d1", status: "ready", pages: 12 });
    expect(cardForStored(en, { ...doc, status: "needs_review" }, "k").status).toBe("needs_review");
    expect(cardForStored(en, { ...doc, pages: 0 }, "k").pages).toBeUndefined();
  });

  it("the ×: stops an upload on its way, cancels a job waiting or being read, and takes a read one out of the question", () => {
    expect(removal(card("a", "uploading"))).toEqual({ stop: "upload", unchoose: null });
    expect(removal(card("a", "queued"))).toEqual({ stop: "job", unchoose: null });
    expect(removal(card("a", "processing"))).toEqual({ stop: "job", unchoose: null });
    expect(removal(read("a"))).toEqual({ stop: null, unchoose: "doc-a" });
    expect(removal({ ...card("a", "failed"), jobId: undefined })).toEqual({ stop: null, unchoose: null });
  });

  it("an upload used as a source anyway is ready, or on 'To check' when its reading noticed something", () => {
    const noticed = read("a", { status: "noticed", noticed: { ref: "r", kind: "answer", line: "…" } });
    expect(usedAsSource(noticed)).toMatchObject({ status: "ready", noticed: undefined });
    expect(usedAsSource({ ...noticed, reviewPages: [3] }).status).toBe("needs_review");
    expect(usedAsSource({ ...noticed, note: "Text addressed to an AI" }).status).toBe("needs_review");
  });

  it("in a case, chooses what is read and not chosen yet", () => {
    const pending = [read("a"), read("b", { status: "needs_review" }), card("c", "processing"), read("d")];
    expect(readToChoose(pending, [{ documentId: "doc-d", filename: "d.pdf" }])).toEqual([
      { id: "doc-a", filename: "a.pdf" }, { id: "doc-b", filename: "b.pdf" }]);
  });
});
