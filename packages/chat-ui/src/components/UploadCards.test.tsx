// @vitest-environment node
/**
 * Board G13: the upload cards say why a page needs checking, count the pages recognised, and delete only through
 * the worded link; the × takes a file out of the question.
 */
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import en from "../i18n/en";
import { markOrigin } from "../lib/marks";
import type { Attachment } from "../types";
import { AttachmentCard } from "./Chips";

const none = () => {};
const card = (a: Partial<Attachment>, extra: { onDelete?: () => void; onUseAsSource?: () => void } = {}) =>
  renderToStaticMarkup(<AttachmentCard a={{ key: "k", filename: "deed.pdf", status: "ready", ...a } as Attachment} onRemove={none} {...extra} />);

describe("the cards of an upload (board G13)", () => {
  it("says why a page needs checking", () => {
    expect(card({ status: "needs_review", reviewPages: [2], reviewKind: "page_coverage_low" })).toContain("Usable · check p. 2 (hard to read)");
    expect(card({ status: "needs_review", reviewPages: [2] })).toContain("Usable · check p. 2<");  // a kind without words: no brackets
  });
  it("says quietly which pages had text recovered, under Ready and under To check, and on no other card (suveryn-tracker#93)", () => {
    const line = "Some text on page 4 was recovered without its layout.";
    const ready = card({ status: "ready", pages: 9, quietNote: line });
    expect(ready).toContain("Ready · 9 pages");
    expect(ready).toContain(`${line}</span>`);
    expect(ready).not.toContain('role="status"');  // a note, not a warning: Ready stays Ready
    const toCheck = card({ status: "needs_review", reviewPages: [2], reviewKind: "page_coverage_low", quietNote: line });
    expect(toCheck).toContain("Usable · check p. 2 (hard to read)");  // why it is To check, unchanged
    expect(toCheck).toContain(line);
    expect(card({ status: "failed", quietNote: line })).not.toContain(line);
    expect(card({ status: "processing", quietNote: line })).not.toContain(line);
    expect(card({ status: "ready", pages: 9 })).not.toContain("recovered");
  });
  it("names a file left out of a .zip, the archive, and why in a sentence of its own (suveryn-tracker#158)", () => {
    const html = card({ status: "failed", notAdded: true, filename: "akte.pdf", archive: "dossier.zip",
                        failure: { kind: "refused", code: "document.password_protected", params: {} } });
    expect(html).toContain("akte.pdf from dossier.zip wasn&#x27;t added. It is protected with a password.");
    expect(card({ status: "failed", notAdded: true, failure: { kind: "refused", code: "upload.empty", params: {} } }))
      .toContain("Not added. This file is empty.");  // refused on arrival, not from an archive
  });
  it("says a file couldn't be read once: a reason without words of its own adds nothing, and leaves choosing to Another file (suveryn-tracker#322)", () => {
    const unread = { kind: "refused", code: "document.unreadable", params: {} } as const;
    const html = renderToStaticMarkup(<AttachmentCard a={{ key: "k", filename: "scan.pdf", status: "failed", failure: unread } as Attachment}
                                                      onRemove={none} onReplace={none} />);
    expect(html).toContain(`>${en.cardFailed.replace("'", "&#x27;")}</span>`);
    expect(html).toContain(`>${en.anotherFile}</`);
    expect(html.match(/couldn&#x27;t be read/gi)).toHaveLength(1);
    expect(html).not.toMatch(/try again|another file\./i);
    expect(card({ status: "failed", failure: { kind: "refused", code: "document.password_protected", params: {} } }))
      .toContain(`${en.cardFailed.replace("'", "&#x27;")} It is protected with a password.`);   // a reason of its own is still said
    expect(card({ status: "failed", notAdded: true, archive: "dossier.zip", failure: unread }))
      .toContain("wasn&#x27;t added. This file couldn&#x27;t be read.");    // after "wasn't added", the words stand alone
  });
  it("counts the pages recognised, not the one being worked on", () => {
    expect(card({ status: "processing", reading: { step: "ocr", done: 4, total: 12 } })).toContain("Recognising text · page 4 of 12");
    expect(card({ status: "processing", reading: { step: "ocr", done: 0, total: 12 } })).toContain(">Recognising text<");
  });
  it("says where sūveryn's own answer came from; one button, and deleting only through the worded link", () => {
    const html = card({ status: "noticed", filename: "Terms.docx",
                        noticed: { ref: "A-7c21e04d", kind: "answer", line: "Made by sūveryn: answer from case 124, 17/10/2026 · sūveryn-ref A-7c21e04d" } },
                      { onDelete: none, onUseAsSource: none });
    const esc = (t: string) => t.replace(/'/g, "&#x27;");
    expect(html).toContain(esc(`${en.noticedTitle({ kind: "answer" })} (case 124, 17 Oct). ${en.cardNoticedNotSource}`));
    expect(html.match(/<button/g)?.length).toBe(3);   // the ×, Use as a source anyway, and the link
    expect(html).toContain(`>${en.deleteUpload}</`);
    expect(html).toContain(en.removeFromQuestion({ file: "Terms.docx" }));  // the × takes it out of the question, never deletes
  });
  it("offers the same quiet delete link on a card that couldn't be read, saying the case in a case", () => {
    const html = renderToStaticMarkup(<AttachmentCard a={{ key: "k", filename: "scan.pdf", status: "failed" } as Attachment}
                                                      onRemove={none} onReplace={none} onDelete={none} inCase />);
    expect(html).toContain(`>${en.anotherFile}</`);
    expect(html).toContain(`class="ui-link-button card-attachment-delete"`);
    expect(html).toContain(`>${en.deleteUploadFromCase}</`);
  });
  it("reads the case and the date from a mark in any language", () => {
    expect(markOrigin("Gemaakt door sūveryn: antwoord uit dossier 124, 17-10-2026 · sūveryn-ref A-1")).toMatchObject({ caseRef: "124" });
    expect(markOrigin("Créé par sūveryn : réponse du dossier 2026/0611, 19/10/2026 · sūveryn-ref A-1")?.date?.getDate()).toBe(19);
    expect(markOrigin("Made by sūveryn: answer, 19/10/2026 · sūveryn-ref A-1")).toBeNull();  // a personal chat: no case
  });
});
