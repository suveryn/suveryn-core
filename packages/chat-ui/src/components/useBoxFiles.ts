/**
 * The files in a question box, from the paperclip to the send: uploaded into the place the box asks in, read, and each
 * shown as its card (board 13) until it goes with a turn. One piece for every question box: a conversation's and a
 * playbook's (suveryn-tracker#330: the playbook's had its own copy, which dropped a file it couldn't read without a
 * word). Each box has its own files; what a box does with them on send is its own.
 */
import { useEffect, useRef, useState, type Dispatch, type SetStateAction } from "react";
import { cancelJob, confirmAsSource, deleteDocument, isArchiveUpload, uploadDocument } from "../api";
import { useT } from "../i18n";
import { inTurn } from "../lib/turns";
import { afterCheck, archiveCards, attachmentFromJob, checkJobs, documentsChanged, removal, uploadsToCheck, usedAsSource } from "../lib/uploads";
import type { Attachment } from "../types";
import { type Failure, failureText, said } from "./FailureNotice";

let counter = 0;
const nextKey = () => `f${Date.now().toString(36)}-${++counter}`;

export type BoxFiles = {
  files: Attachment[];
  setFiles: Dispatch<SetStateAction<Attachment[]>>;
  /** Upload files into the box's place; an archive becomes a card per document in it and per file left out. */
  attach: (files: File[]) => Promise<void>;
  /** The card's ×: a file on its way or being read is cancelled; one already read only leaves the box. */
  remove: (key: string) => Attachment | undefined;
  /** *Another file* on a card that couldn't be read: that card goes, the new files come. */
  replace: (key: string, files: File[]) => void;
  /** A file that looks like sūveryn's own output, used as a source after all (docs/design/chat-ui.md §6). */
  useAsSource: (key: string) => Promise<void>;
  /** The card's quiet delete link: a stored file is deleted, one that stored nothing only leaves. */
  deleteCard: (key: string) => Promise<void>;
};

export function useBoxFiles({ caseId, onDocumentsChanged, onProblem }: {
  /** The place the files are uploaded into: a case, or the person's own documents (null). */
  caseId: string | null;
  onDocumentsChanged: () => void;
  onProblem: (failure: Failure) => void;
}): BoxFiles {
  const m = useT();
  const [files, setFiles] = useState<Attachment[]>([]);
  // the box's callbacks as they are now, so a new function each render doesn't restart the checks below
  const told = useRef({ onDocumentsChanged, onProblem });
  told.current = { onDocumentsChanged, onProblem };
  const changed = () => told.current.onDocumentsChanged();
  const problem = (f: Failure) => told.current.onProblem(f);
  const uploads = useRef(new Map<string, AbortController>());  // uploads still being sent, by card

  // The files still being read, checked until each is read, couldn't be read, or is cancelled. A job the server no
  // longer knows comes back as "lost": its card says the page lost track of it, instead of "reading" for ever.
  useEffect(() => {
    const open = uploadsToCheck(files, []);
    if (open.length === 0) return;
    const t = setTimeout(async () => {
      const checked = await checkJobs(open.map((a) => a.jobId!));
      setFiles((p) => p.map((a) => afterCheck(m, a, checked)).filter((a) => a.status !== "cancelled"));
      if (documentsChanged(checked)) changed();
    }, 1500);
    return () => clearTimeout(t);
  // eslint-disable-next-line react-hooks/exhaustive-deps -- changed() reads the callback as it is now
  }, [files, m]);

  const attach = async (picked: File[]) => {
    for (const file of picked) {
      const key = nextKey();
      const abort = new AbortController();
      uploads.current.set(key, abort);
      setFiles((p) => [...p, { key, filename: file.name, status: "uploading" }]);
      try {
        // Refused by the rate limit: wait the gateway's time and send it again (lib/turns.ts), the card uploading.
        const job = await inTurn(() => uploadDocument(file, (fraction) =>
          setFiles((p) => p.map((a) => (a.key === key ? { ...a, progress: fraction } : a))), caseId, abort.signal),
          () => setFiles((p) => p.map((a) => (a.key === key ? { ...a, progress: undefined } : a))), abort.signal);
        if (isArchiveUpload(job)) {
          const cards = archiveCards(m, job, nextKey);
          setFiles((p) => p.flatMap((a) => (a.key === key ? cards : [a])));
        } else {
          setFiles((p) => p.map((a) => (a.key === key ? attachmentFromJob(m, { ...a, jobId: job.id }, job) : a)));
        }
        changed();
      } catch (e) {
        if ((e as Error).name === "AbortError") continue;  // cancelled while it was sent: its card is gone
        // Refused on arrival (a file sūveryn doesn't read, or too large; a full queue only after waiting its turns): not
        // added, rather than unreadable.
        setFiles((p) => p.map((a) => (a.key === key ? { ...a, status: "failed", notAdded: true, error: (e as Error).message } : a)));
      } finally {
        uploads.current.delete(key);
      }
    }
  };

  const remove = (key: string) => {
    const a = files.find((x) => x.key === key);
    setFiles((p) => p.filter((x) => x.key !== key));
    if (!a) return undefined;
    const { stop } = removal(a);
    if (stop === "upload") uploads.current.get(key)?.abort();
    else if (stop === "job") cancelJob(a.jobId!).then(changed).catch((e: unknown) => problem(e));
    return a;
  };

  const replace = (key: string, picked: File[]) => { remove(key); void attach(picked); };

  const useAsSource = async (key: string) => {
    const a = files.find((x) => x.key === key);
    if (!a?.documentId) return;
    try {
      await confirmAsSource(a.documentId, caseId);
      setFiles((p) => p.map((x) => (x.key === key ? usedAsSource(x) : x)));
      changed();
    } catch (e) { problem(said(e, m.useAsSourceFailed({ why: (e as Error).message }))); }
  };

  const deleteCard = async (key: string) => {
    const a = files.find((x) => x.key === key);
    if (!a) return;
    // a card that couldn't be read stored nothing: deleting it only takes it away
    if (!a.documentId) { setFiles((p) => p.filter((x) => x.key !== key)); return; }
    try {
      await deleteDocument(a.documentId, "clean", caseId);
      setFiles((p) => p.filter((x) => x.key !== key));
      changed();
    } catch (e) { problem(said(e, m.deleteDocumentFailed({ file: a.filename, why: failureText(e) }))); }
  };

  return { files, setFiles, attach, remove, replace, useAsSource, deleteCard };
}
