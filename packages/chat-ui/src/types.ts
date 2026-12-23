/** UI-side types for the conversation: turns and attachments. Wire types are in api.ts. */
import type { Calculation, Citation, JobProgress, JobStatus, Noticed, StreamStatus, SupportSpan, AnswerWarning } from "./api";
import type { Message } from "./lib/messages";

/** A file attached to the user's turn. Lives on the user's message, never on the reply. */
export type Attachment = {
  key: string;
  filename: string;
  status: "uploading" | "noticed" | JobStatus;  // noticed: read, but it looks like sūveryn's own output (asks first)
  jobId?: string;
  documentId?: string;
  error?: string;
  progress?: number; // upload progress, 0-1, while status is "uploading"
  pages?: number;    // once read: its pages (none for Word, Markdown and CSV)
  reading?: JobProgress | null;  // while the server reads it: how far it has got
  failure?: Message;             // failed: why, as a code of the registry (lib/review.ts failureText)
  lost?: boolean;                // failed because the server no longer knows the upload: the page's own words (uploadLost)
  reviewPages?: number[]; // with status needs_review: pages to check (text may be missing, or text addressed to an AI)
  reviewKind?: string;    // why those pages: the warning's kind (page_coverage_low, layout_failed), for the card's words (board G13)
  note?: string;          // once read: what puts it on "To check", in a sentence: text addressed to an AI (suveryn-tracker#26)
  quietNote?: string;     // once read: text recovered without its layout, and on which pages: a note, never "To check" (#93)
  removed?: boolean; // the document was deleted; its name was taken out (suveryn-tracker#12)
  noticed?: Noticed;  // sūveryn's export mark found in the file (docs/design/chat-ui.md §6)
  notAdded?: boolean; // failed on arrival: refused, or left out of its archive. Nothing went wrong reading it
  archive?: string;   // left out of this .zip (with notAdded; why: failure)
  stored?: true;      // read from a stored question: its id and name only; what its reading noticed is looked up when shown (#314)
};

/** A document chosen under *Ask about* (docs/design/chat-ui.md §10). ``removed``: deleted since, its
 *  name taken out as an attachment's is (the server's ``redact``). */
export type Chosen = { documentId: string; filename: string; removed?: boolean };

/** ``about``: in a case, the documents the question was asked about; absent: the whole case. */
/** ``seq``: the turn's number in its conversation on the server, once stored (suveryn-tracker#251): what the next
 *  question follows, what Regenerate asks again and Save to case names; a refused question has none. ``follows``: the id of the turn it follows (a
 *  conversation is a tree, as the server keeps it; null: the first), lib/versions.ts. */
export type UserTurn = { id: string; role: "user"; text: string; attachments: Attachment[]; about?: Chosen[]; seq?: number;
                         follows?: string | null;
                         /** stored in a shape this version can't read: its words are shown, the rest of it can't be (#159) */
                         unreadable?: true };

export type AssistantTurn = {
  id: string;
  seq?: number;
  /** The id of the turn it follows, its question: an answer's versions are its question's answers (lib/versions.ts). */
  follows?: string | null;
  role: "assistant";
  text: string;
  citations: Citation[];
  calculations?: Calculation[];
  supportSpans?: SupportSpan[]; // what the source card marks, from the server (suveryn-tracker#25); absent: the answer was stopped, nothing is marked
  /** What the checks found, as the server says it (suveryn-tracker#157): the lines under the answer and the marks in it
   *  (a figure to check, a flagged marker) are all read from it (``lib/answer.ts``). */
  warnings?: AnswerWarning[];
  /** The chosen documents were too large to read whole: their best-matching passages were read (§10). */
  partial?: boolean;
  /** … and that was because others were asking at the same time (suveryn-tracker#187): asked again when it is quiet, more is read. */
  busy?: boolean;
  /** Saved to its case as a document (docs/design/chat-ui.md §5): which one. */
  saved?: { documentId: string; filename: string };
  // stopped: the person stopped it; the text so far stays, unchecked. unreadable: stored in a shape this version can't
  // read, kept in its place and said as such, never its unchecked words (the founder's "Grey line", #159)
  status: "streaming" | "done" | "stopped" | "error" | "unreadable";
  step?: StreamStatus;      // while streaming: the server's latest pipeline step
  grounded: boolean; // the request included documents
  error?: string;
  /** Why it failed, as the message the server sent (a code of the registry with its kind and values), which the
   *  page words in the reader's language when it is shown (VM regression e0f2e26, finding 10: a French failure
   *  reopened in Dutch read half French). ``error`` stays for a reason that came without one. */
  failure?: Message;
  /** The connection dropped mid-answer: the text so far stays, unchecked, with *Regenerate* (§5). */
  cutOff?: boolean;
  model?: string;
  /** Asked *Thorough* (docs/design/chat-ui.md §5): the conversation's mode, restored when it is reopened. */
  thinking?: boolean;
  /** What the model thought before answering, and for how long: "Thought for 14 s" above the answer. */
  reasoning?: string;
  thoughtSeconds?: number;
  /** *Thorough* thought past its allowance without an answer: this answer was written without thinking. */
  thinkingCut?: boolean;
  /** The question named one of the documents ("de Franstalige volmacht"): only that one was read. */
  narrowedTo?: string;
  /** The model stopped at its length limit (``finish_reason`` "length"): the answer is cut off, or, after
   *  thinking, never began (Pod check of a318b65: an empty *Thorough* answer with no word why). */
  truncated?: boolean;
};

export type Turn = UserTurn | AssistantTurn;

export const isReady = (a: Attachment) => a.status === "ready" || a.status === "needs_review";
export const isPending = (a: Attachment) => ["uploading", "queued", "processing"].includes(a.status);
/** Stays in the composer when a question is sent (§5): still being read (it counts for the next
 *  question once ready), or failed (its card offers another file). */
export const staysInComposer = (a: Attachment) => isPending(a) || a.status === "failed";
