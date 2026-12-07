/**
 * Uploads still being read: asking the server how each is doing, and what its card shows.
 *
 * The server forgets a finished job an hour after it ends (rag/service.py, ``JOB_RETENTION_S``), and a
 * restart forgets them all. A restart also ends every session, so the page signs out and its cards go
 * with it; the case that remains is a page that stopped asking for over an hour (a laptop asleep, a tab
 * the browser froze) and wakes to a job the server no longer knows. It answered 404, and the chat took
 * that for a passing error: the card said "reading" for ever, asked again every 1.5 s, and a question
 * waited for it (audit of 4 November 2026, finding 2). Now such a job is ``lost``: the card says the page
 * lost track of the upload and to add it again if it isn't in the documents, which are refreshed.
 */
import { getJob, HttpError, type ArchiveUpload, type Job, type StoredDocument } from "../api";
import type { Messages } from "../i18n";
import { isReady, type Attachment, type Chosen } from "../types";
import { cardNote, cardQuietNote, checkPages, readingNotes, reviewKind, toCheck } from "./readingNotes";
import { failureOf } from "./messages";
import { unlisted } from "./listed";


/** The server's answer for a job: the job, or ``lost`` when it no longer knows it (404). */
export type Checked = Job | "lost";

/** Whether an attachment is still with the server: waiting, or being read. */
export const stillReading = (a: Attachment): boolean => !!a.jobId && (a.status === "queued" || a.status === "processing");

/** One job's state, or ``lost`` (the server doesn't know it: ``request.not_found``); throws on anything else, which is
 *  worth asking again. */
export async function checkJob(id: string, get: (id: string) => Promise<Job> = getJob): Promise<Checked> {
  try {
    return await get(id);
  } catch (e) {
    if (e instanceof HttpError && failureOf(e).code === "request.not_found") return "lost";
    throw e;
  }
}

/** Every job's state, by id. A job whose check failed for another reason (the network, a 503 while the
 *  gateway starts) is left out: it is asked again next round. */
export async function checkJobs(ids: string[], get: (id: string) => Promise<Job> = getJob): Promise<Map<string, Checked>> {
  const out = new Map<string, Checked>();
  await Promise.all(ids.map(async (id) => {
    try { out.set(id, await checkJob(id, get)); } catch { /* asked again next round */ }
  }));
  return out;
}

/** The card for an attachment, from its job. */
export function attachmentFromJob(m: Messages, a: Attachment, j: Job): Attachment {
  const noticed = j.noticed && (j.status === "ready" || j.status === "needs_review") ? j.noticed : undefined;
  // Text addressed to an AI puts it on "To check" too, and says so once on the card (suveryn-tracker#26)
  const status = j.status === "ready" && toCheck(readingNotes(j.warnings)) ? "needs_review" : j.status;
  return { ...a, status: noticed ? "noticed" : status, noticed, documentId: j.document_id ?? undefined,
           error: j.error ?? undefined, reviewPages: checkPages(j.warnings), reviewKind: reviewKind(j.warnings), pages: j.pages ?? undefined,
           note: cardNote(m, j.warnings) ?? undefined, quietNote: cardQuietNote(m, j.warnings) ?? undefined,
           reading: j.status === "processing" ? j.progress ?? null : null, failure: j.failure ?? undefined };
}

/** The card after a round of checks: unchanged if its job wasn't checked, failed and interrupted if lost. */
export function afterCheck(m: Messages, a: Attachment, checked: Map<string, Checked>): Attachment {
  const c = a.jobId ? checked.get(a.jobId) : undefined;
  if (c === undefined) return a;
  if (c === "lost") return { ...a, status: "failed", lost: true, failure: undefined, reading: null };
  return attachmentFromJob(m, a, c);
}

// ------------------------------------------------------------------------- the composer's cards
// What App.tsx decides about an upload's card, apart from React so it can be tested (audit of 4 November 2026,
// App.tsx in slices; lib/ask.ts and lib/documentActions.ts came first).

/** The uploads to ask about this round: a question box's files still with the server. A question never takes a file
 *  still being read (it stays in the box: ``staysInComposer``), so a sent turn has none to ask about. */
export function uploadsToCheck(files: Attachment[]): Attachment[] {
  return files.filter(stillReading);
}

/** What a person's turn in a playbook's conversation takes from its question box (suveryn-tracker#330): the files read
 *  into the case (well, or with something to check), by id; and whether it must wait, for a file still on its way or
 *  being read. A file that couldn't be read, or that looks like sūveryn's own output and isn't used as a source, stays
 *  in the box with its card and is not sent. */
export function turnFiles(files: Attachment[]): { documents: string[]; keys: Set<string>; wait: boolean } {
  const going = files.filter((a) => !!a.documentId && isReady(a));
  return { documents: going.map((a) => a.documentId!), keys: new Set(going.map((a) => a.key)),
           wait: files.some((a) => a.status === "uploading" || stillReading(a)) };
}

/** Whether a round of checks changed the documents: a job finished (read, failed, cancelled) or was lost. */
export function documentsChanged(checked: Map<string, Checked>): boolean {
  return [...checked.values()].some((c) => c === "lost" || !["queued", "processing"].includes(c.status));
}

/** An archive's card becomes a card per document in it, and one per file left out, saying why. */
export function archiveCards(m: Messages, upload: ArchiveUpload, key: () => string): Attachment[] {
  return [
    ...upload.jobs.map((j) => attachmentFromJob(m, { key: key(), filename: j.filename, status: "queued", jobId: j.id }, j)),
    ...upload.skipped.map((s): Attachment => ({ key: key(), filename: s.name, status: "failed", notAdded: true,
                                               archive: upload.archive, failure: s.failure })),
  ];
}

/** A stored document attached again: read already, on "To check" as a fresh upload's card would be, and with the
 *  same lines for what its reading noticed. */
export function cardForStored(m: Messages, d: StoredDocument, key: string): Attachment {
  return { key, filename: d.filename, documentId: d.id, reviewPages: checkPages(d.warnings), reviewKind: reviewKind(d.warnings), pages: d.pages || undefined,
           note: cardNote(m, d.warnings) ?? undefined, quietNote: cardQuietNote(m, d.warnings) ?? undefined,
           status: needsReview(d) ? "needs_review" : "ready" };
}

/** Whether a stored document is put on "To check": its reading noticed something, or the server says so. A state a newer
 *  server names is put there too: the person looks, rather than taking it as read (#159). */
function needsReview(d: StoredDocument): boolean {
  if (toCheck(readingNotes(d.warnings))) return true;
  switch (d.status) {
    case "ok": return false;
    case "needs_review": return true;
    default: return unlisted(d.status, true);
  }
}

/** The card's ×: what else it does. A document still on its way stops its upload; one waiting or being read
 *  cancels its job; one read only leaves this question (and, in a case, the Ask about choice). */
export function removal(a: Attachment): { stop: "upload" | "job" | null; unchoose: string | null } {
  const stop = a.status === "uploading" ? "upload" : (a.status === "queued" || a.status === "processing") && a.jobId ? "job" : null;
  return { stop, unchoose: a.documentId ?? null };
}

/** An upload that looked like sūveryn's own output, used as a source anyway: ready, or on "To check" when its
 *  reading noticed something. */
export function usedAsSource(a: Attachment): Attachment {
  return { ...a, status: a.reviewPages?.length || a.note ? "needs_review" : "ready", noticed: undefined };
}

/** In a case an upload is chosen as soon as it is read (docs/design/chat-ui.md §10): those not chosen yet. */
export function readToChoose(pending: Attachment[], about: Chosen[]): { id: string; filename: string }[] {
  return pending.filter((a) => isReady(a) && a.documentId && !about.some((x) => x.documentId === a.documentId))
    .map((a) => ({ id: a.documentId!, filename: a.filename }));
}
