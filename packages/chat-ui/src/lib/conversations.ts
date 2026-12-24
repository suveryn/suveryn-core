/**
 * Saved conversations (suveryn-tracker#5): what is sent to the server and how it comes back.
 * The server stores the turns as given, under the signed-in user; see the gateway's conversations.py.
 */
import { lang, t } from "../i18n";
import { day, dayInYear, sameYear } from "../i18n/format";
import type { ChatResponse, StoredTurn } from "../api";
import type { AnswerTurn, QuestionTurn, UnreadableTurn } from "../generated/gateway";
import type { AssistantTurn, Turn } from "../types";
import { answerPatch } from "./ask";
import { messageText, type Message } from "./messages";
import { opened, type Conversation } from "./versions";
import { unlisted } from "./listed";
import { limits } from "../generated/limits";

/** A random UUID (v4). Not crypto.randomUUID: that needs a secure context, and an appliance may be reached over plain http. */
export function newConversationId(): string {
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

/** The first question, on one line and no longer than the sidebar shows: the conversation's name in the sidebar. */
export function conversationTitle(turns: Turn[]): string {
  const first = turns.find((t) => t.role === "user")?.text.replace(/\s+/g, " ").trim() ?? "";
  if (!first) return t().conversationFallbackTitle;
  return first.length > limits.screen.sidebar_title_chars ? `${first.slice(0, limits.screen.sidebar_title_chars - 1).trimEnd()}…` : first;
}

/** A question or an answer as the gateway gives it back (suveryn-tracker#251; ``parent``: the turn it follows), with its
 *  number (``seq``): the turns a conversation of questions holds, and one of them this version can't read, kept in its
 *  place (suveryn-tracker#159). A run's turns are read by the run's own view. */
type Stored = QuestionTurn | AnswerTurn | UnreadableTurn;
const asked = (turn: StoredTurn): turn is Stored =>
  turn.kind === "question" || turn.kind === "answer" || (turn.kind === "unreadable" && turn.role !== "playbook");

/** The newest stored answer to the question numbered ``question``: one that follows it (``parent``). ``known``: answers
 *  this page already had, none of which is the one sought (a version asked for just now, not stored yet, is not an
 *  earlier one). */
export function answerTo(turns: StoredTurn[], question: number, known: Set<number | undefined> = new Set()): number | undefined {
  const answers = turns.filter((t): t is AnswerTurn => t.kind === "answer" && !known.has(t.seq) && t.parent === question);
  return answers.at(-1)?.seq;
}

/** The number the server gave the answer to the question numbered ``question``, stopped (or cut off) before the stream
 *  said it: it is stored as the connection closes, so the conversation is read again (``read``) a few times until it
 *  is there. With the turns read, to know it whether shown or not. ``known``: as for ``answerTo``. Undefined if it
 *  never comes, or the conversation can't be read. */
export async function answerStored(read: () => Promise<StoredTurn[]>, question: number, known: Set<number | undefined> = new Set(),
                                   tries = 5, wait = 300): Promise<{ answer: number; turns: StoredTurn[] } | undefined> {
  for (let i = 0; i < tries; i++) {
    if (i > 0) await new Promise((r) => setTimeout(r, wait));
    try {
      const turns = await read();
      const answer = answerTo(turns, question, known);
      if (answer !== undefined) return { answer, turns };
    } catch { /* not readable now: try again */ }
  }
  return undefined;
}

/** A turn the server stored, as the screen shows it: a question with the documents it showed (by id: their names
 *  as the documents here know them, or taken out when deleted), an answer as it ended. ``conversationId``/``seq`` is
 *  its id: the mark of its Word file, and what a document saved from it names (its provenance's ``message``). */
function fromServer(turn: Stored, question: QuestionTurn | undefined, conversationId: string, nameOf: (id: string) => string | undefined): Turn {
  const id = `${conversationId}/${turn.seq}`;
  const named = (documentId: string) => {
    const filename = nameOf(documentId);
    return filename === undefined ? { documentId, filename: "", removed: true } : { documentId, filename };
  };
  if (turn.kind === "unreadable") {
    // kept in its place, so what follows it still shows (the founder's "Grey line", #159): a question keeps the words the
    // person typed, an answer is said as a message this version can't show, never its unchecked words
    return turn.role === "user" ? { id, seq: turn.seq, role: "user", text: turn.text, attachments: [], unreadable: true }
      : { id, seq: turn.seq, role: "assistant", text: "", citations: [], grounded: false, status: "unreadable" };
  }
  if (turn.kind === "question") {
    const about = turn.about.map(named);
    return { id, seq: turn.seq, role: "user", text: turn.text,
             attachments: turn.attached.map((d) => ({ key: d, status: "ready" as const, stored: true as const, ...named(d) })),
             ...(about.length ? { about } : {}) };
  }
  // the answer as the stream's last event says one, which the page reads one way (lib/ask.ts, answerPatch)
  const done: ChatResponse = { id, answer: turn.text, model: turn.model ?? "", citations: turn.citations, calculations: turn.calculations,
                               support_spans: turn.support_spans, warnings: turn.warnings, reasoning: turn.reasoning,
                               thought_seconds: turn.thought_seconds, thinking_cut: turn.thinking_cut, finish_reason: turn.finish_reason,
                               narrowed_to: turn.narrowed_to, complete: turn.complete, busy: turn.busy, asked_again: turn.asked_again,
                               usage: { prompt_tokens: 0, completion_tokens: 0 } };
  const answer: AssistantTurn = {
    id, seq: turn.seq, role: "assistant", citations: [], grounded: (question?.document_ids.length ?? 0) > 0,
    ...answerPatch(done, { thought: "", partial: (question?.about.length ?? 0) > 0 && turn.complete === false }),
    ...(question?.thinking ? { thinking: true } : {}),
  } as AssistantTurn;
  const narrowed = turn.narrowed_to !== null ? nameOf(turn.narrowed_to) : undefined;
  if (narrowed) answer.narrowedTo = narrowed;
  else delete answer.narrowedTo;
  switch (turn.outcome) {
    case "done": return answer;
    case "stopped": return { ...answer, status: "stopped", supportSpans: undefined };
    case "failed": {
      const failure: Message | null = turn.failure;
      return { ...answer, text: "", status: "error", ...(failure ? { failure, error: messageText(failure, t()) } : {}) };
    }
    // an ending a newer server names: never shown as a finished answer, its words unchecked (#159)
    default: return unlisted(turn.outcome, { id, seq: turn.seq, role: "assistant", text: "", citations: [], grounded: false, status: "unreadable" });
  }
}

/** Every turn of a conversation read back from the server, as the screen keeps it, each naming the turn it follows by
 *  its id (``follows``). The screen shows one branch of them (``savedConversation``), and switches between an answer's
 *  versions within them (lib/versions.ts). */
export function readTurns(stored: StoredTurn[], conversationId = "", nameOf: (id: string) => string | undefined = () => undefined): Turn[] {
  const raw = stored.filter(asked);
  const questions = new Map(raw.flatMap((s) => (s.kind === "question" ? [[s.seq, s] as const] : [])));
  const read = raw.map((saved) => fromServer(saved, saved.kind === "answer" && saved.parent !== null ? questions.get(saved.parent) : undefined,
                                             conversationId, nameOf));
  const idOf = new Map(raw.map((s, i) => [s.seq, read[i].id]));
  return read.map((turn, i) => ({ ...turn, follows: (raw[i].parent !== null ? idOf.get(raw[i].parent) : undefined) ?? null }) as Turn);
}

/** A conversation read back from the server: every turn as the screen keeps it, and the newest answer of each
 *  question shown, with what followed it (lib/versions.ts). */
export const savedConversation = (stored: StoredTurn[], conversationId = "", nameOf: (id: string) => string | undefined = () => undefined): Conversation =>
  opened(readTurns(stored, conversationId, nameOf));

/** "Today", "Yesterday", "8 Oct" or "8 Oct 2025" (in the current language): when a conversation last changed. */
export function dayLabel(iso: string, now: Date = new Date()): string {
  const d = new Date(iso);
  const days = Math.round((startOfDay(now) - startOfDay(d)) / 86_400_000);
  if (days === 0) return t().today;
  if (days === 1) return t().yesterday;
  return sameYear(d, now) ? day(d) : dayInYear(d);
}

const startOfDay = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();

/** True if a conversation cites or attaches this document. */
export function usesDocument(turns: Turn[], documentId: string): boolean {
  return turns.some((t) => (t.role === "user"
    ? t.attachments.some((a) => a.documentId === documentId) || (t.about ?? []).some((c) => c.documentId === documentId)
    : t.citations.some((c) => c.source?.document_id === documentId)));
}


/** A conversation's name in a list: its title, or "Shielded conversation" for one in a strictly
 *  confidential case, whose title the lists that span cases don't carry (docs/design/chat-ui.md §11). */
export function listedTitle(c: { title: string | null; shielded?: boolean; titles?: Record<string, string> | null }): string {
  // a playbook run's: its title in the reader's language, the pack's words (decision of 12 November 2026)
  return c.shielded || c.title === null ? t().shieldedConversation : c.titles?.[lang()] || c.title;
}

/** The documents this page knows, by id, for a sent file's line (suveryn-tracker#314): the place open first, then everything
 *  the person may see (a conversation opened from another place). */
export function documentLookup<D extends { id: string }>(place: D[], everything: D[]): (id: string) => D | undefined {
  const byId = new Map(everything.map((d) => [d.id, d]));
  for (const d of place) byId.set(d.id, d);
  return (id) => byId.get(id);
}
