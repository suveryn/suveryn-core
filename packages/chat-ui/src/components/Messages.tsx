/**
 * The conversation turns. Only the user's turn has a bubble; the assistant's reply has none and is
 * marked by the teal brand-mark outline. Model output is rendered as React text only (lib/answer.ts),
 * never as HTML. Under an answer: the cited sources, copy and download, calculation notes and the
 * "not sourced" notices that tell a reader what to check. A citation opens its passage in the source
 * panel beside the conversation (``SourcePanel``, docs/design/chat-ui.md §5, artboard 11).
 */
import {
  Brain, Calculator, Check, ChevronLeft, ChevronRight, CircleAlert, Copy, Download, EyeOff, ExternalLink, FileSpreadsheet, FileText, Files,
  FolderInput, RotateCcw, Square, TriangleAlert, X
} from "lucide-react";
import { Fragment, useEffect, useId, useRef, useState } from "react";
import { Button, IconButton, InlineNotice, LinkButton, MenuButton, SourceRef, SplitButton, TextButton, Toolbar } from "../ui";
import { originalUrl, type Calculation, type Citation, type CitationIssue, type StoredDocument } from "../api";
import { lang, useT } from "../i18n";
import { calculationChecks, citationIssues, citedNumbers, figuresToCheck, instructionLikeWarning, stripMarkers, toBlocks, type Segment, type Table } from "../lib/answer";
import { citationIssueText, figuresOf, type AnswerExport } from "../lib/export";
import { listAnd } from "../lib/lists";
import { rememberFormat, useFormat, type FormatKind } from "../lib/downloadFormat";
import { answerExport, officeText } from "../lib/saved";
import { useWatermark, withWatermark } from "../lib/watermark";
import { markedByMeaning, sourceParts, verdictOf } from "../lib/sources";
import { statusText } from "../lib/status";
import { thoughtTime } from "../lib/thinking";
import {
  copyText, downloadText, formatSource, formatSourceMarkdown, formatSources, safeFileName, sourceFileName,
  type Format,
} from "../lib/copy";
import type { AssistantTurn, Attachment, UserTurn } from "../types";
import { AssistantMark } from "./Brand";
import { besideRetry, messageText, noticeOf } from "../lib/messages";
import { AttachmentChip, attachmentNotes } from "./Chips";
import { cardForStored } from "../lib/uploads";
import { lookIcon } from "./FailureNotice";

/** Why an answer failed, in the reader's language now: from its code when it has one, else the words kept. */
export function failureWords(turn: Pick<AssistantTurn, "failure" | "error">, m: ReturnType<typeof useT>): string {
  // a turn saved before failures were messages kept a bare word: it has the words of the day it failed
  return turn.failure && typeof turn.failure === "object" ? messageText(turn.failure, m) : turn.error || "";
}

/** The same beside *Regenerate*, which is the way to try again: the sentence leaves that to the button (#312). */
export function failureWordsBesideRetry(turn: Pick<AssistantTurn, "failure" | "error">, m: ReturnType<typeof useT>): string {
  const words = failureWords(turn, m);
  // a turn that kept only its sentence still gives way where that is a kind's own
  return besideRetry(words, turn.failure && typeof turn.failure === "object" ? turn.failure : {}, m);
}

/** A person's sent files: their chips, and under them a line for each that needs a check, saying why (a chip has no
 *  room, a tooltip no keyboard or touch: board 85, suveryn-tracker#313). A file read from a stored turn is drawn as the
 *  documents this page knows say it now (``documentOf``, #314), worded in the reader's language. One piece for a
 *  question and for a person's turn in a playbook's conversation (#329). */
export function SentFiles({ attachments, documentOf }: { attachments: Attachment[]; documentOf?: (id: string) => StoredDocument | undefined }) {
  const m = useT();
  const shown = attachments.map((a) => {
    const d = a.stored && a.documentId && !a.removed ? documentOf?.(a.documentId) : undefined;
    return d ? cardForStored(m, d, a.key) : a;
  });
  if (!shown.length) return null;
  return (
    <>
      <div className="attachments">{shown.map((a) => <AttachmentChip key={a.key} a={a} />)}</div>
      {attachmentNotes(shown, m).map((n) => (
        <p key={n.key} className="attachment-note">
          <TriangleAlert size={12} aria-hidden /><span>{n.text}</span>
        </p>
      ))}
    </>
  );
}

/** The user's turn: attachment chips above a bubble (the only bubble in the conversation). A question sent from this page
 *  keeps its files as their cards were. A stored one knows a file's id only, so ``documentOf`` (the documents this page
 *  knows) gives what its reading noticed, worded now in the reader's language: a reopened or shared conversation still
 *  says which files need a check, and why (suveryn-tracker#314). */
export function UserMessage({ turn, documentOf }: { turn: UserTurn; documentOf?: (id: string) => StoredDocument | undefined }) {
  const m = useT();
  // What the question was asked about (§10), so whoever reads the conversation knows what each answer read.
  const about = (turn.about ?? []).map((c) => (c.removed ? m.sourceRemoved : c.filename));
  return (
    <div className="turn-user">
      <SentFiles attachments={turn.attachments} documentOf={documentOf} />
      {turn.text && <div className="bubble">{turn.text}</div>}
      {/* stored in a shape this version can't read: its words, and a quiet note that the rest can't be shown (#159) */}
      {turn.unreadable && <InlineNotice icon={<EyeOff size={14} />}>{m.messagePartUnreadable}</InlineNotice>}
      {about.length > 0 && (
        <p className="asked-about"><Files size={12} aria-hidden /><span>{m.askAbout} <b>{about.join(", ")}</b></span></p>
      )}
    </div>
  );
}

/** A small ghost button that copies text and confirms it ("Copied") for two seconds. */
function CopyButton({ text, label, what }: { text: string; label: string; what: string }) {
  const m = useT();
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  useEffect(() => {
    if (state === "idle") return;
    const t = setTimeout(() => setState("idle"), 2000);
    return () => clearTimeout(t);
  }, [state]);
  return (
    <Button variant="plain" className="copy-button" aria-label={m.copyWhat({ what })} title={m.copyWhat({ what })}
            onPress={async () => setState((await copyText(text)) ? "copied" : "failed")}>
      {state === "copied" ? <Check size={13} aria-hidden className="ui-icon-ok" /> : <Copy size={13} aria-hidden />}
      <span aria-live="polite">{state === "copied" ? m.copied : state === "failed" ? m.copyFailed : label}</span>
    </Button>
  );
}

/** A small ghost button with a menu: save as plain text (.txt) or Markdown (.md). */
function DownloadButton({ filename, text, what }: {
  filename: (format: Format) => string; text: (format: Format) => string; what: string;
}) {
  const m = useT();
  const mark = useWatermark();  // a strictly confidential case: the watermark is the first line (§11)
  return (
    <MenuButton className="copy-button" aria-label={m.downloadWhat({ what })} menuLabel={m.download}
                items={[{ id: "txt", label: m.textFile }, { id: "md", label: m.markdownFile }]} placement="bottom end"
                onAction={(f) => downloadText(filename(f as Format), withWatermark(text(f as Format), mark()))}>
      <Download size={13} aria-hidden />
      <span>{m.download}</span>
    </MenuButton>
  );
}

/** The id of the source panel: the open citation marker points at it (``aria-controls``). */
const SOURCE_PANEL = "source-panel";

/** A citation's file name as shown: "Source removed" for a deleted document's, "Unnamed document" if unknown. */
/** Where a source is: its page, when it has one, and the case it is in or the reader's own space. */
function sourcePlace(m: ReturnType<typeof useT>, page: number | null | undefined, caseRef: string | null | undefined): string {
  if (page) return caseRef ? m.sourcePlacePage({ page, ref: caseRef }) : m.sourcePlacePageOwn({ page });
  return caseRef ? m.sourcePlace({ ref: caseRef }) : m.sourcePlaceOwn;
}

function sourceName(c: Citation, filenames: Map<string, string>, m: ReturnType<typeof useT>): string {
  return c.removed ? m.sourceRemoved : (c.source && filenames.get(c.source.document_id)) || m.unnamedDocument;
}

const NONE: ReadonlySet<string> = new Set();

/** What the server sent around a cited passage (``context``), before and after it; null when it has none, or when
 *  the context doesn't hold the passage where it says (then the passage is shown alone, as before). */
export function contextAround(c: Citation): { before: string; after: string } | null {
  const ctx = c.context;
  if (!ctx || c.removed || ctx.text.slice(ctx.start, ctx.end) !== c.text) return null;
  const before = ctx.text.slice(0, ctx.start), after = ctx.text.slice(ctx.end);
  return before || after ? { before, after } : null;
}

/**
 * The source panel (docs/design/chat-ui.md §5, artboard 11): one source of an answer beside the
 * conversation. The file, the page and the case; previous and next between the answer's sources; the
 * passage, with the sentences the claim rests on in a teal wash and the rest dimmed; what the check
 * found, in words; *Open document at p. 3* and *Copy passage*. Esc closes it (from inside it, or anywhere when no
 * answer is being written: App), and the focus goes back to what opened it.
 *
 * *Open document* opens the file as uploaded in a new tab, a PDF at the cited page (board G11). A playbook fact's
 * passage whose document was deleted since (not in ``present``) offers the passage's download instead.
 */
export function SourcePanel({ turn, open, filenames, caseRef, present = NONE, caseId = null, verdict: said, note, countAlways = false, onSource, onClose }: {
  turn: AssistantTurn; open: OpenSource; filenames: Map<string, string>; caseRef: string | null;
  present?: ReadonlySet<string>; caseId?: string | null;
  /** A playbook's fact (board P02): what its check found, in place of an answer's, and how a date was worked out. */
  verdict?: { ok: boolean; text: string } | null; note?: string;
  /** "1 of 1" and its arrows also for a single source (board P02). */
  countAlways?: boolean;
  onSource: (s: OpenSource) => void; onClose: () => void;
}) {
  const m = useT();
  const here = useRef<HTMLElement>(null);
  const opener = useRef<Element | null>(null);
  const { n, occ } = open;
  // The focus moves into the panel when a citation outside it opens a source, and back to the last
  // such citation when the panel closes.
  useEffect(() => {
    const from = document.activeElement;
    if (here.current && !here.current.contains(from)) {
      opener.current = from;
      here.current.focus();
    }
  }, [n, occ]);
  useEffect(() => () => { if (opener.current instanceof HTMLElement && opener.current.isConnected) opener.current.focus(); }, []);
  const quote = useRef<HTMLQuoteElement>(null);
  const available = turn.citations.length;
  const cited = citedNumbers(turn.text, available);
  const citation = turn.citations[n - 1];
  const at = cited.indexOf(n);
  const filename = sourceName(citation, filenames, m);
  const opensAtPage = /\.pdf$/i.test(filename);  // a browser opens a PDF at a page; a deck (a slide numbered as a page) is downloaded
  // the text around the passage on its page, dimmed (board G11); the passage alone when there is none
  const around = contextAround(citation);
  // Scroll the passage (not the page) to the first marked sentence: a long passage shows only its start.
  useEffect(() => {
    const box = quote.current, first = box?.querySelector("mark");
    if (box && first instanceof HTMLElement) box.scrollTop = Math.max(0, first.offsetTop - box.clientHeight / 3);
  }, [n, occ]);
  const found = verdictOf(turn, n, occ);
  const verdict = said !== undefined ? said : found === null ? null
    : found.kind === "unchecked" ? { ok: false, text: m.verdictUnchecked }
    : found.kind === "issues" ? { ok: false, text: [...new Set(found.issues.map((i) => citationIssueText(i, m)))].join(" ") }
    : { ok: true, text: found.kind === "source" ? m.verdictSource : m.verdictSentence };
  const go = (to: number) => onSource({ n: cited[to], occ: null });

  return (
    <aside id={SOURCE_PANEL} className="source-panel" aria-label={m.source({ n })} ref={here} tabIndex={-1}
           onKeyDown={(e) => { if (e.key === "Escape" && !e.defaultPrevented) { e.preventDefault(); onClose(); } }}>
      <header className="source-panel-head">
        <span className="cite-num source-panel-num" aria-hidden>{n}</span>
        <span className="source-panel-title">
          <span className="source-panel-file">{filename}</span>
          <span className="source-panel-where">{sourcePlace(m, citation.source?.page, caseRef)}</span>
        </span>
        {(cited.length > 1 || countAlways) && at >= 0 && <>
          <IconButton size="small" label={m.previousSource} isDisabled={at === 0} onPress={() => go(at - 1)}><ChevronLeft size={16} aria-hidden /></IconButton>
          <span className="source-panel-count">{m.sourceOf({ i: at + 1, total: cited.length })}</span>
          <IconButton size="small" label={m.nextSource} isDisabled={at === cited.length - 1} onPress={() => go(at + 1)}><ChevronRight size={16} aria-hidden /></IconButton>
        </>}
        <IconButton size="small" label={m.closeSource} onPress={onClose}><X size={16} aria-hidden /></IconButton>
      </header>
      <div className="source-panel-body">
        {citation.removed ? <p className="caption">{m.sourceRemovedCaption}</p> : <>
          <blockquote className="source-panel-text" ref={quote}>
            {around && <span className="source-context">{around.before}</span>}
            {sourceParts(turn, n, occ).map((part, i) => (part.mark
              ? <mark key={i} className={part.mark === "term" ? "source-match" : "source-span"}>{part.text}</mark>
              : <Fragment key={i}>{part.text}</Fragment>))}
            {around && <span className="source-context">{around.after}</span>}
          </blockquote>
          {verdict && (
            <p className="source-panel-verdict" data-ok={verdict.ok || undefined}>
              {verdict.ok ? <Check size={14} aria-hidden /> : <TriangleAlert size={14} aria-hidden />}
              <span>{verdict.text}</span>
            </p>
          )}
          {note && <p className="caption source-panel-note">{note}</p>}
          {markedByMeaning(turn, n, occ) && <p className="caption">{m.markedByMeaning}</p>}
          <p className="caption">{m.sourceCaption}</p>
        </>}
      </div>
      {!citation.removed && (
        <footer className="source-panel-actions">
          {citation.source && present.has(citation.source.document_id) && (
            <LinkButton variant="text" className="copy-button source-open" newTab
                        href={originalUrl(citation.source.document_id, caseId, opensAtPage ? citation.source.page : null)}>
              <ExternalLink size={13} aria-hidden />
              <span>{opensAtPage && citation.source.page ? m.openAtPage({ page: citation.source.page }) : m.openDocument}</span>
            </LinkButton>
          )}
          <CopyButton text={formatSource(n, citation, filename)} label={m.copyPassage} what={m.passageWhat({ n })} />
          {!(citation.source && present.has(citation.source.document_id)) && <DownloadButton filename={(f) => sourceFileName(n, filename, citation.source?.page, f)} what={m.sourceN({ n })}
                          text={(f) => (f === "md" ? formatSourceMarkdown(n, citation, filename) : formatSource(n, citation, filename)) + "\n"} />}
        </footer>
      )}
    </aside>
  );
}

/**
 * The assistant's turn: no bubble, marked by the teal brand-mark outline. Citation markers [n]
 * become buttons that open the source (citations[n-1]); only cited sources are listed below.
 */
/** Saving an answer to its case (docs/design/chat-ui.md §5): only in a case, for a contributor. */
export type SaveToCase = {
  caseRef: string;
  saved: { documentId: string; filename: string } | null;  // saved, and still in the case
  undoable: boolean;                                       // saved during this visit: Undo is offered
  onSave: () => Promise<void>;
  onOpen: () => void;
  onUndo: () => Promise<void>;
};

/** The source open in the panel: its number and, opened from a marker, which marker (``occ``), so the
 *  panel shows what that claim rests on; null from the source list: every claim citing it. */
export type OpenSource = { n: number; occ: number | null };

/** "Thought for 14 s" above a *Thorough* answer (§5): a button that opens the reasoning, which is
 *  never checked the way the answer is, and says so. Not in Copy or the downloads. */
function ThoughtFor({ reasoning, seconds }: { reasoning: string; seconds?: number }) {
  const m = useT();
  const [open, setOpen] = useState(false);
  const panel = useId();
  return (
    <div className="answer-thought">
      <Button variant="plain" className="answer-thought-toggle" aria-expanded={open} aria-controls={panel} onPress={() => setOpen(!open)}>
        <Brain size={13} aria-hidden />
        <span>{seconds !== undefined ? m.thoughtFor({ time: thoughtTime(seconds) }) : m.reasoningLabel}</span>
        <ChevronRight size={13} aria-hidden className="answer-thought-chevron" />
      </Button>
      {open && (
        <div id={panel} className="answer-thought-body">
          <p className="caption">{m.reasoningNote}</p>
          {reasoning.split(/\n{2,}/).map((para, i) => <p key={i}>{para}</p>)}
        </div>
      )}
    </div>
  );
}

/** What an answer says about how it was made (VM regression 03c8f74): written without thinking after *Thorough*
 *  thought too long (finding 1), and the one document read when the question named it (decision 2). */
export function AnswerNotes({ turn }: { turn: Pick<AssistantTurn, "thinkingCut" | "narrowedTo"> }) {
  const m = useT();
  return (
    <>
      {turn.thinkingCut && <InlineNotice icon={<CircleAlert size={14} />}>{m.thinkingCut}</InlineNotice>}
      {turn.narrowedTo && <p className="answer-basis"><FileText size={13} aria-hidden /><span>{m.narrowedTo({ file: turn.narrowedTo })}</span></p>}
    </>
  );
}

/** An answer's versions (board 81, suveryn-tracker#251): ‹ n / total ›, first in its actions. The arrows are disabled
 *  at the ends (and while an answer is written), never hidden. After a switch the page says the new number, not what
 *  changed below it, and keeps the focus on an arrow (App.tsx). */
export type AnswerVersions = { of: string; n: number; total: number; busy: boolean; onPrevious: () => void; onNext: () => void };

function VersionSwitch({ versions, alone = false }: { versions: AnswerVersions; alone?: boolean }) {
  const m = useT();
  const { n, total, busy } = versions;
  return (
    <>
      <span role="group" className="answer-versions" aria-label={m.answerVersion({ n, total })} data-versions-of={versions.of}>
        <IconButton size="compact" label={m.previousAnswer} isDisabled={busy || n <= 1} onPress={versions.onPrevious}><ChevronLeft size={16} aria-hidden /></IconButton>
        <span className="answer-versions-count" aria-hidden>{m.versionCount({ n, total })}</span>
        <IconButton size="compact" label={m.nextAnswer} isDisabled={busy || n >= total} onPress={versions.onNext}><ChevronRight size={16} aria-hidden /></IconButton>
      </span>
      {!alone && <span className="answer-actions-divider" aria-hidden />}
    </>
  );
}

/** *Regenerate*, last in an answer's actions (board 81): the same question again, this answer kept. */
function RegenerateButton({ onPress }: { onPress: () => void }) {
  const m = useT();
  return (
    <Button variant="plain" className="copy-button regenerate" onPress={onPress} title={m.regenerate} aria-label={m.regenerate}>
      <RotateCcw size={13} aria-hidden /><span>{m.regenerate}</span>
    </Button>
  );
}

/** How a failed answer reads: by the message it carries; cut off by a dropped connection, a part that is down. */
const failedLook = (turn: AssistantTurn) =>
  noticeOf(turn.cutOff ? { kind: "unavailable", code: "system.unavailable" } : turn.failure ?? { kind: "internal", code: "system.internal" });

export function AssistantMessage({ turn, question, filenames, caseRef = null, save = null, source = null, onSource, onRegenerate = null,
                                  askedAbout = null, versions = null }: {
  turn: AssistantTurn; question: string; filenames: Map<string, string>;
  /** The documents the question was asked about (§10), by id; null when it was asked about everything. The answer names
   *  the documents it rests on (board G18) when that isn't what the line under the question already says (#311). */
  askedAbout?: string[] | null;
  /** The case the conversation is in (null: personal), named in the export mark. */
  caseRef?: string | null;
  save?: SaveToCase | null;
  /** This answer's source open in the panel, if any; ``onSource`` opens one (or closes it, pressed again). */
  source?: OpenSource | null;
  onSource: (s: OpenSource) => void;
  /** Ask the same question again, this answer kept as a version (board 81): on a finished, stopped or failed answer. */
  onRegenerate?: (() => void) | null;
  /** Its versions, when it has more than one. */
  versions?: AnswerVersions | null;
}) {
  const m = useT();
  const open = source?.n ?? null;
  const openOcc = source?.occ ?? null;
  const available = turn.citations.length;
  const cited = citedNumbers(turn.text, available);
  const nameOf = (c: Citation) => sourceName(c, filenames, m);
  const toggle = (n: number, occ: number | null = null) => onSource({ n, occ });
  // Copy and download only what is still there: a deleted document's passage was taken out.
  const citedItems = cited.filter((n) => !turn.citations[n - 1].removed)
    .map((n) => ({ n, citation: turn.citations[n - 1], filename: nameOf(turn.citations[n - 1]) }));
  const allSources = formatSources(citedItems);
  // The documents cited, each once, in the order the answer first cites them.
  const basisById = new Map(citedItems.map((i) => [i.citation.source?.document_id ?? i.filename, i.filename]));
  const basis = [...basisById.values()];
  // Asked about chosen documents and resting on exactly those: the line under the question has said it.
  const basisIsAsked = !!askedAbout && askedAbout.length === basisById.size && askedAbout.every((id) => basisById.has(id));
  // What the checks found, one list (suveryn-tracker#157): the lines under the answer and the marks in it.
  const flagged = figuresToCheck(turn.warnings);
  // A stopped answer keeps its markers and the passages they point to, but was never checked.
  const settled = turn.status === "done" || turn.status === "stopped";
  const issues = turn.status === "done" ? citationIssues(turn.warnings) : [];
  const aimedAtAi = instructionLikeWarning(turn.warnings, turn.text, turn.citations.length, m);
  const flaggedMarkers = new Set(issues.map((i) => i.marker));
  const blocks = toBlocks(turn.text, settled ? available : 0, turn.status === "done" ? flagged : []);
  // Word and Excel downloads carry the same warnings and sources as the chat (lib/saved.ts).
  const mark = useWatermark();
  const exported = (): AnswerExport => answerExport(turn, question, nameOf, m, caseRef, new Date(), mark());
  const render = (segments: Segment[]) => segments.map((s, j) =>
    s.kind === "text" ? <Fragment key={j}>{s.text}</Fragment> :
    s.kind === "bold" ? <strong key={j}>{s.text}</strong> :
    s.kind === "flag" ? <mark key={j} className="unverified">
                          {s.bold ? <strong>{s.text}</strong> : s.text}</mark> :
    <Button key={j} variant="plain" className={`cite-marker${open === s.n && (openOcc === null || openOcc === s.occ) ? " active" : ""}${flaggedMarkers.has(s.occ) ? " flagged" : ""}`}
            aria-controls={open === s.n ? SOURCE_PANEL : undefined}
            onPress={() => toggle(s.n, s.occ)} aria-expanded={open === s.n && (openOcc === null || openOcc === s.occ)}
            aria-label={m.sourceLabel({ n: s.n, file: nameOf(turn.citations[s.n - 1]) })
                        + (flaggedMarkers.has(s.occ) ? `. ${m.citationIssueTitle}` : "")}>{s.n}</Button>);

  if (turn.status === "unreadable") {
    // Stored in a shape this version can't read: kept in its place, quietly, so the conversation keeps its shape and the
    // reader knows something is missing; never its unchecked words, nothing to act on but its versions (the founder's
    // "Grey line", #159).
    return (
      <div className="turn-assistant">
        <AssistantMark />
        <div className="answer">
          <InlineNotice icon={<EyeOff size={14} />}>{m.messageUnreadable}</InlineNotice>
          {versions && (
            <Toolbar label={m.answerActions} className="answer-actions"><VersionSwitch versions={versions} /></Toolbar>
          )}
        </div>
      </div>
    );
  }

  if (turn.status === "error") {
    // A cut-off answer keeps what arrived, unchecked, and says so under its last word (§5, artboard 09);
    // any other failure shows nothing of the attempt (the gateway's contract).
    return (
      <div className="turn-assistant">
        <AssistantMark />
        <div className="answer">
          {turn.cutOff && blocks.map((b, i) => (b.kind === "table"
            ? <AnswerTable key={i} table={b} render={render} done={false} exported={exported} />
            : b.kind === "li" ? <li key={i}>{render(b.segments)}</li> : <p key={i}>{render(b.segments)}</p>))}
          {/* how it reads follows its message (suveryn-tracker#156): a model that is down, or a connection that dropped, is
              calm; a refusal or something nobody planned for is in full ink */}
          <p className="answer-failed" data-tone={failedLook(turn).tone}>
            <span className="answer-failed-icon" aria-hidden>{lookIcon(failedLook(turn))}</span>
            <span>{turn.cutOff ? m.answerCutOff : failureWords(turn, m) ? m.answerFailed({ why: onRegenerate ? failureWordsBesideRetry(turn, m) : failureWords(turn, m) }) : m.answerFailedPlain}</span>
          </p>
          {/* a failed version offers only Regenerate, with its arrows (board 81) */}
          {(versions || onRegenerate) && (
            <Toolbar label={m.answerActions} className="answer-actions">
              {versions && <VersionSwitch versions={versions} />}
              {onRegenerate && <RegenerateButton onPress={onRegenerate} />}
            </Toolbar>
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="turn-assistant">
      <AssistantMark />
      {/* still live when stopped, so the notice that it stopped is read out */}
      <div className="answer" aria-live={turn.status === "streaming" || turn.status === "stopped" ? "polite" : undefined}>
        {/* Thorough (§5): what the model thought, collapsed, once the answer has begun */}
        {turn.reasoning && (turn.text || settled) && <ThoughtFor reasoning={turn.reasoning} seconds={turn.thoughtSeconds} />}
        {settled && <AnswerNotes turn={turn} />}
        {/* Which documents the answer rests on, before it (docs/design/chat-ui.md §5), when the question was asked
            about chosen documents (§10, board G18): a fact from the wrong deed shows at a glance (Pod check of 470b9da).
            Asked about the whole case, the sources line under the answer says it when they are from one document (board
            G02), and the line shows too when the answer draws on several (board G19, state 4). */}
        {settled && (askedAbout ? basis.length > 0 && !basisIsAsked : basis.length > 1) && (
          <p className="answer-basis"><FileText size={13} aria-hidden /><span>{m.basedOn({ count: basis.length, names: basis.join(", ") })}</span></p>
        )}
        {settled && turn.partial && <InlineNotice icon={<CircleAlert size={14} />}>{m.partialRead}</InlineNotice>}
        {blocks.map((b, i) => (b.kind === "table"
          ? <AnswerTable key={i} table={b} render={render} done={turn.status === "done"} exported={exported} />
          : b.kind === "li" ? <li key={i}>{render(b.segments)}</li> : <p key={i}>{render(b.segments)}</p>))}
        {turn.status === "streaming" && (turn.text
          ? <WaitingDots />                                              /* answer is arriving */
          : <p className="waiting" role="status"><WaitingDots /><span>{statusText(turn.step) ?? m.sending}</span></p>)}

        {turn.status === "done" && turn.calculations?.map((c, i) => <CalculationNote key={i} calc={c} checks={calculationChecks(turn.warnings, i)} />)}
        {turn.status === "done" && flagged.length > 0 && <UnverifiedNote figures={flagged} />}
        {issues.length > 0 && <CitationIssuesNote issues={issues} />}
        {turn.status === "done" && aimedAtAi && (
          <InlineNotice icon={<TriangleAlert size={14} />} tone="error">{aimedAtAi}</InlineNotice>
        )}

        {turn.status === "stopped" && (
          <InlineNotice icon={<Square size={12} fill="currentColor" strokeWidth={0} />}>{m.answerStopped}</InlineNotice>
        )}


        {settled && cited.length > 0 && (
          <div className="sources">
            {/* one rule for sources (handover of 31 October 2026): the marker, the file and page, one link */}
            <span className="sources-label">{m.sourcesLabel}</span>
            <span className="sources-list">
              {cited.map((n, i) => {
                const c = turn.citations[n - 1], page = c.source?.page;
                return (
                  <span key={n} className="sources-item">
                    {i > 0 && <span className="sources-sep" aria-hidden>·</span>}
                    <SourceRef n={n} text={nameOf(c) + (page ? `, ${m.pageShort({ page })}` : "")} name={page ? m.sourceLabelPage({ n, file: nameOf(c), page }) : m.sourceLabel({ n, file: nameOf(c) })}
                               active={open === n} removed={!!c.removed} onPress={() => toggle(n)} />
                  </span>
                );
              })}
            </span>
          </div>
        )}

        {/* being written: its arrows, disabled, and nothing else (board 81) */}
        {turn.status === "streaming" && versions && (
          <Toolbar label={m.answerActions} className="answer-actions"><VersionSwitch versions={versions} alone /></Toolbar>
        )}
        {/* stopped: Copy and Regenerate (no Word, no Save: finished answers only) */}
        {turn.status === "stopped" && (versions || onRegenerate || turn.text) && (
          <Toolbar label={m.answerActions} className="answer-actions">
            {versions && <VersionSwitch versions={versions} />}
            {turn.text && <CopyButton label={m.copy} what={m.answerWithSources}
                                      text={[stripMarkers(turn.text), allSources].filter(Boolean).join("\n\n")} />}
            {onRegenerate && <RegenerateButton onPress={onRegenerate} />}
          </Toolbar>
        )}
        {turn.status === "done" && (turn.text || versions || onRegenerate) && (
          <Toolbar label={m.answerActions} className="answer-actions">
            {versions && <VersionSwitch versions={versions} />}
            {turn.text && <CopyButton label={m.copy} what={m.answerWithSources}
                        text={[stripMarkers(turn.text), allSources].filter(Boolean).join("\n\n")} />}
            {turn.text && <DownloadFormats kind="answer"
                             formats={[{ id: "docx", label: m.downloadWord, what: mark() ? m.downloadWordWhatConfidential : m.downloadWordWhat,
                                         hint: m.formatWordHint },
                                       { id: "md", label: m.markdownFile, what: m.downloadMarkdownWhat, hint: m.formatMarkdownHint }]}
                             make={async (format) => {
                               const name = `${safeFileName(question)}.${format}`;
                               if (format === "md") {
                                 const { answerToMarkdown } = await import("../lib/textfiles");
                                 return [name, new Blob([answerToMarkdown(exported(), officeText(m), lang())], { type: "text/markdown;charset=utf-8" })];
                               }
                               const { answerToWord } = await import("../lib/office");
                               return [name, await answerToWord(exported(), officeText(m), lang())];
                             }} />}
            {save && <SaveToCaseActions save={save} />}
            {onRegenerate && <RegenerateButton onPress={onRegenerate} />}
          </Toolbar>
        )}

        {/* stopped at the length limit: say so, and what to do (Pod check of a318b65) */}
        {turn.status === "done" && turn.truncated && (
          <InlineNotice icon={<TriangleAlert size={14} />} tone="error">
            {turn.text.trim() ? m.answerTruncated : m.thoughtTooLong}
          </InlineNotice>
        )}
        {turn.status === "done" && cited.length === 0 && turn.text.trim() !== "" && (
          <InlineNotice icon={<CircleAlert size={14} />}>{turn.grounded ? m.noSourceCited : m.notGrounded}</InlineNotice>
        )}
      </div>
    </div>
  );
}

/**
 * Flags figures in the answer that are in no source and weren't calculated by the server: the
 * model worked them out or made them up (it is told never to do arithmetic itself).
 */
function UnverifiedNote({ figures }: { figures: string[] }) {
  const m = useT();
  return (
    <InlineNotice icon={<TriangleAlert size={14} />} tone="error">{m.messages["answer.figure_unverified"](figuresOf(figures, m))}</InlineNotice>
  );
}

/** A Markdown table in an answer, as a real table (so copy and paste into Excel or Word keeps the
 *  columns), with an Excel download under it once the answer is complete. */
function AnswerTable({ table, render, done, exported }: {
  table: Table; render: (s: Segment[]) => React.ReactNode; done: boolean; exported: () => AnswerExport;
}) {
  const m = useT();
  const align = (i: number) => table.align[i] ?? undefined;
  return (
    <div className="answer-table">
      <div className="answer-table-scroll">
        <table>
          <thead><tr>{table.header.map((c, i) => <th key={i} style={{ textAlign: align(i) }}>{render(c)}</th>)}</tr></thead>
          <tbody>{table.rows.map((r, j) => (
            <tr key={j}>{r.map((c, i) => <td key={i} style={{ textAlign: align(i) }}>{render(c)}</td>)}</tr>))}
          </tbody>
        </table>
      </div>
      {done && (
        <DownloadFormats kind="table"
                         formats={[{ id: "xlsx", label: m.downloadExcel, what: m.downloadExcelWhat },
                                   { id: "csv", label: m.csvFile, what: m.downloadCsvWhat }]}
                         make={async (format) => {
                           const a = exported(), name = `${safeFileName(a.question)}.${format}`;
                           if (format === "csv") {
                             const { tableToCsv } = await import("../lib/textfiles");
                             return [name, new Blob([tableToCsv(table, officeText(m), a.watermark)], { type: "text/csv;charset=utf-8" })];
                           }
                           const { tableToExcel } = await import("../lib/office");
                           return [name, await tableToExcel(table, a, officeText(m))];
                         }} />
      )}
    </div>
  );
}

/**
 * A download made in the browser, as a split button (docs/design/chat-ui.md §6, "Other formats"): the
 * word makes the person's default format; the chevron's menu offers both, and the one chosen becomes
 * the default (lib/downloadFormat.ts). Says so if the file can't be made.
 */
function DownloadFormats({ kind, formats, make }: {
  kind: FormatKind; formats: { id: string; label: string; what: string; hint?: string }[]; make: (format: string) => Promise<[string, Blob]>;
}) {
  const m = useT();
  const preferred = useFormat(kind);
  const current = formats.find((f) => f.id === preferred) ?? formats[0];
  const [state, setState] = useState<"idle" | "busy" | "failed">("idle");
  // Not disabled while busy: a disabled button loses the focus, which would drop to the page.
  const run = async (format: string) => {
    if (state === "busy") return;
    setState("busy");
    try {
      const [name, blob] = await make(format);
      const { saveBlob } = await import("../lib/office");
      saveBlob(name, blob);
      setState("idle");
    } catch {
      setState("failed");
    }
  };
  const Icon = kind === "table" ? FileSpreadsheet : FileText;
  return (
    <SplitButton className="copy-button" label={current.what} onPress={() => run(current.id)}
                 moreLabel={m.otherFormats} menuLabel={m.downloadFormat} selected={current.id}
                 items={formats.map(({ id, label, hint }) => ({ id, label, description: hint }))}
                 onAction={(id) => { rememberFormat(kind, id as never); void run(id); }}>
      <Icon size={13} aria-hidden />
      <span aria-live="polite">{state === "busy" ? m.preparingDownload : state === "failed" ? m.downloadFailed : current.label}</span>
    </SplitButton>
  );
}

/**
 * *Save to case*, then "✓ Saved to case 123 as <file>.docx" with *Open* and, during this visit, *Undo*
 * (docs/design/chat-ui.md §5, artboard 16). The focus follows: to *Open* once saved, back to *Save to
 * case* after Undo, so a keyboard user isn't left on a button that disappeared.
 */
function SaveToCaseActions({ save }: { save: SaveToCase }) {
  const m = useT();
  const [busy, setBusy] = useState(false);
  const here = useRef<HTMLSpanElement>(null);
  const moved = useRef(false);
  useEffect(() => {
    if (!moved.current) return;
    moved.current = false;
    here.current?.querySelector("button")?.focus();
  }, [save.saved]);
  const act = async (what: () => Promise<void>) => {
    setBusy(true);
    try { await what(); moved.current = true; } finally { setBusy(false); }
  };
  return (
    <span className="save-to-case" ref={here}>
      {save.saved ? (<>
        <span role="status" className="saved-note">
          {/* that it is never a source is said here, where a phone shows it too (board 85, #313): one sentence, wrapping as text */}
          <Check size={13} aria-hidden /><span>{m.savedToCase({ ref: save.caseRef, file: save.saved.filename })}</span>
        </span>
        <TextButton link onPress={save.onOpen}>{m.openSaved}</TextButton>
        {save.undoable && <TextButton link isDisabled={busy} onPress={() => act(save.onUndo)}>{m.undoSave}</TextButton>}
      </>) : (
        <Button variant="plain" className="copy-button" isDisabled={busy} onPress={() => act(save.onSave)}
                aria-label={m.saveToCaseIn({ ref: save.caseRef })} title={m.saveToCaseIn({ ref: save.caseRef })}>
          <FolderInput size={13} aria-hidden /><span aria-live="polite">{busy ? m.savingToCase : m.saveToCase}</span>
        </Button>
      )}
    </span>
  );
}

/**
 * Facts in a cited sentence that the cited source doesn't contain (suveryn-tracker#11): a figure or date
 * from another source, or a name the source spells differently. One line per fact, once each.
 */
function CitationIssuesNote({ issues }: { issues: CitationIssue[] }) {
  const m = useT();
  const lines = [...new Set(issues.map((i) => citationIssueText(i, m)))];
  return (
    <InlineNotice icon={<TriangleAlert size={14} />} tone="error">{lines.join(" ")}</InlineNotice>
  );
}

/**
 * Says how a calculated figure was made: by the server, exactly, from figures the model copied
 * from the sources (never the model's own arithmetic). Flags figures that aren't in the sources.
 */
function CalculationNote({ calc, checks }: { calc: Calculation; checks: { failed: string | null; figures: string[] } }) {
  const m = useT();
  if (calc.result === null) {
    return (
      <InlineNotice icon={<CircleAlert size={14} />} tone="error">{m.calcFailed({ expression: calc.expression, why: messageText({ kind: "warning", code: checks.failed ?? "calc.unreadable" }, m) })}</InlineNotice>
    );
  }
  const missing = checks.figures;
  return (
    <InlineNotice icon={missing.length ? <CircleAlert size={14} /> : <Calculator size={14} />} tone={missing.length ? "error" : "note"}>
      {m.calculatedBy} {calc.expression} = <strong>{calc.result}</strong>.{" "}
      {missing.length > 0 ? m.messages["calc.figure_unverified"](figuresOf(missing, m)) : m.calcAllSourced}
      {calc.read_as?.length ? ` ${m.calcReadAs({ figures: listAnd(calc.read_as), comma: calc.read_with === "," })}` : null}
    </InlineNotice>
  );
}

/**
 * The working indicator (suveryn-tracker#6): three small outlined rounded squares, like the brand mark,
 * bouncing in turn. Neutral colour; still for people who prefer reduced motion.
 */
function WaitingDots() {
  return <span className="waiting-dots" aria-hidden><i /><i /><i /></span>;
}
