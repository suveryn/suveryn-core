/**
 * The question box: text, the paperclip for documents, attachment chips, the case's playbooks (a teal
 * chip with a menu; docs/design/chat-ui.md) and the model picker. Sending is disabled while the
 * model is unavailable or an attachment is still being read; Enter sends, Shift+Enter starts a new line.
 *
 * On a narrow screen (`compact`, §2) it is one pill: the question, one "+" menu for the document, the
 * playbook and the model, and send. On the start screen, "Work in a case" chooses a case (§2, artboard 01).
 */
import {
  ArrowUp, Check, ChevronDown, Files, Folder, FolderPlus, Languages, Lock, Paperclip, Plus, Route, SlidersHorizontal, Square, TriangleAlert
} from "lucide-react";
import { keepDraft, readDraft } from "../lib/draft";
import { useEffect, useReducer, useRef, useState, type KeyboardEvent } from "react";
import type { Case, DocumentLanguageChoice, ModelInfo, PlaybookInfo } from "../api";
import type { Attachment } from "../types";
import { isPending } from "../types";
import { lang, LANGS, LANGUAGE_NAMES, useT } from "../i18n";
import { ACCEPTED_FILES } from "../lib/formats";
import { playbookWords } from "../lib/playbooks";
import { modelName } from "../lib/model";
import { ActionMenu, Button, DocumentPicker, IconButton, TextArea, useFilePicker, type MenuEntry, type PickItem } from "../ui";
import { AttachmentCard } from "./Chips";
import { defaultModel, loadingNote, ModelPicker } from "./ModelPicker";

/** Ask about (docs/design/chat-ui.md §10): the case's documents to choose from, and the choice. */
type AskAbout = {
  items: PickItem[];
  selected: string[];
  /** The chosen documents' names, in order, for the button. */
  names: string[];
  onChange: (ids: string[]) => void;
};

type Props = {
  /** In a case where the person may ask: Ask about. */
  askAbout?: AskAbout | null;
  /** In a case: the line under the box, when it has something of its own to say (the chosen documents are gone).
   *  With documents chosen and nothing to say, the line is empty: the chip says what is read (#311). */
  caseNote?: string | null;
  /** The person can't ask here at all (someone else's shared conversation, a closed case, a reader):
   *  the box takes no typing. Not for a passing reason such as the server being unreachable, when
   *  the typed text waits to be sent. */
  locked?: boolean;
  attachments: Attachment[];
  models: ModelInfo[];            // installed models (GET /v1/models)
  chosenModel: string | null;     // null: the default model
  onChooseModel: (id: string) => void;
  /** *Thorough* for this conversation (docs/design/chat-ui.md §5). */
  thinking: boolean;
  onThinking: (on: boolean) => void;
  disabledReason: string | null; // why sending is impossible right now, shown under the input
  busy: boolean;                 // an answer is being written
  onAttach: (files: File[]) => void;
  onRemoveAttachment: (key: string) => void;
  /** An attachment that looks like sūveryn's own output: use it as a source anyway, or delete it. */
  onUseAsSource?: (key: string) => void;
  onDeleteAttachment?: (key: string) => void;
  onSend: (text: string) => void;
  /** Stop the answer being written (docs/design/chat-ui.md §5): in the send button's place, and Esc. */
  onStop?: () => void;
  /** The open case's reference: the question box and the line under it name the case (§5); null in the personal space. */
  caseReference?: string | null;
  /** The open case's type as shown ("Verkoop"), for the playbook menu's title. */
  caseType?: string | null;
  /** The playbooks that fit the open case, and what to do when one is chosen. In a case the chip is always there
   *  (suveryn-tracker#228): with none, its menu says so. null: not read yet (no chip); no onPlaybook: no chip. */
  playbooks?: PlaybookInfo[] | null;
  /** Starts the playbook, its document in `documentLanguage` (#288): the choice made in the menu, or null for the
   *  case's setting. Resolves false when nothing was started (the choice is kept then). */
  onPlaybook?: (slug: string, documentLanguage: DocumentLanguageChoice | null) => void | Promise<boolean>;
  /** The case's document language (#288): what the Playbook menu's language row starts from; null is Automatic. */
  caseDocumentLanguage?: string | null;
  /** The case's manager's way to its type, offered in the menu when no playbook fits (board 80); null for everyone else. */
  onChangeType?: (() => void) | null;
  /** Per playbook (slug), its last run in this case in words (board P04, 9); none for one never run here. */
  playbookNotes?: Record<string, string>;
  /** One pill with a "+" menu (narrow screens). */
  compact?: boolean;
  /** The line under the box instead of the default (which says where answers come from). */
  hint?: string | null;
  placeholder?: string;
  /** The start screen's "Work in a case": the open cases to choose from, and a new one. */
  workInCase?: { cases: Case[]; onChoose: (c: Case) => void; onNew: (() => void) | null } | null;
};

const CASES_IN_CHIP = 8;

/** What the Playbook menu's language row holds (#288): the choice for the next run, or null for the case's setting.
 *  A choice stays until a run is started with it or another case opens; a start that fails keeps it. */
export function rowChoice(_now: DocumentLanguageChoice | null, event: { choose: DocumentLanguageChoice } | "started" | "case"):
    DocumentLanguageChoice | null {
  return typeof event === "object" ? event.choose : null;
}

/** The Playbook menu's Document language row (board 82, #288): the run's choice, else the case's setting, with the
 *  four options and the case's own marked "The case's setting". For the run being started only. */
export function documentLanguageRow(chosen: DocumentLanguageChoice | null, caseSetting: string | null | undefined,
                                    m: ReturnType<typeof useT>): { now: DocumentLanguageChoice; entry: MenuEntry } {
  const setting = (caseSetting ?? "auto") as DocumentLanguageChoice;
  const now = chosen ?? setting;
  const name = (l: DocumentLanguageChoice) => (l === "auto" ? m.documentLanguageAutomatic : LANGUAGE_NAMES[l]);
  return { now, entry: {
    id: "document-language", label: m.documentLanguage, icon: <Languages size={16} />, meta: name(now),
    // an option says what Automatic does, as the case's settings do; the row's own value stays short (board 82, #310)
    submenu: (["auto", ...LANGS] as DocumentLanguageChoice[]).map((l) => ({
      id: `doclang:${l}`, label: l === "auto" ? m.documentLanguageAutomaticLong : name(l),
      description: l === setting ? m.documentLanguageCaseSetting : undefined })),
    selected: `doclang:${now}`,
  } };
}

/** The playbook menu of a case no playbook fits (board 80, suveryn-tracker#228): one line, as text, and for the case's
 *  manager the one item that changes its type. */
export function emptyPlaybookMenu(caseType: string, manager: boolean, m: ReturnType<typeof useT>): { note: string; entries: MenuEntry[] } {
  return { note: m.noPlaybookForType({ type: caseType }),
           entries: manager ? [{ id: "change-type", label: m.changeCaseType, icon: <SlidersHorizontal size={16} /> }] : [] };
}

export function Composer({ askAbout = null, caseNote = null, locked = false, attachments, models, chosenModel, onChooseModel, thinking, onThinking, disabledReason, busy, onAttach,
                          onRemoveAttachment, onUseAsSource, onDeleteAttachment, onSend, onStop, caseReference, caseType,
                          playbooks = [], onPlaybook, caseDocumentLanguage = null, onChangeType = null, playbookNotes = {}, compact = false, hint = null, placeholder, workInCase = null }: Props) {
  const m = useT();
  // The draft outlives a sign-in in this tab (lib/draft.ts).
  const [text, setTextState] = useState(readDraft);
  const setText = (t: string) => { setTextState(t); keepDraft(t); };
  const wrap = useRef<HTMLDivElement>(null);
  const picker = useFilePicker(ACCEPTED_FILES, true, onAttach);
  const waiting = attachments.some(isPending);
  // A document still being read doesn't hold the question back: it counts for the next one once ready (§5).
  const reason = disabledReason;
  const note = loadingNote(models, chosenModel);
  const canSend = !reason && !busy && text.trim().length > 0;
  const attachLabel = caseReference ? m.attachToCase({ ref: caseReference }) : m.attachDocument;

  const send = () => {
    if (!canSend) return;
    onSend(text.trim());
    setText("");
  };
  // Stopping: the button gives way to send, so the focus goes to the question box, where the next
  // question may already be typed (the input stays usable while an answer is written).
  const stop = () => {
    onStop?.();
    wrap.current?.querySelector("textarea")?.focus();
  };
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      send();  // while an answer is written this does nothing: the text waits
    } else if (e.key === "Escape" && busy && onStop) {
      e.preventDefault();
      stop();
    }
  };

  // In a case, the chip is always there once the case's playbooks are read; with none, the menu says so (board 80).
  const chip = !!caseReference && !!onPlaybook && playbooks !== null;
  const none = chip && playbooks.length === 0;
  const empty = emptyPlaybookMenu(caseType ?? "", !!onChangeType, m);
  const noneLine = empty.note;
  const changeType = empty.entries;
  // The run's document language (board 82): chosen here for the next start only; another case starts again from its own
  const [docLang, row] = useReducer(rowChoice, null);
  useEffect(() => row("case"), [caseReference]);
  const languageRow = documentLanguageRow(docLang, caseDocumentLanguage, m);
  const setDocLang = (choose: DocumentLanguageChoice) => row({ choose });
  const startPlaybook = (slug: string) => {
    void Promise.resolve(onPlaybook?.(slug, docLang)).then((started) => { if (started !== false) row("started"); });
  };
  const playbookEntries: MenuEntry[] = (playbooks ?? []).map((p) => ({
    id: p.slug, label: playbookWords(p, lang()).title, icon: <Route size={16} />,
    description: [playbookWords(p, lang()).summary, `v${p.version}`].filter(Boolean).join(" · "),
    meta: p.covered ? m.covered : m.notCovered, metaTone: p.covered ? "teal" as const : "warn" as const,
    metaIcon: p.covered ? <Check size={13} aria-hidden /> : <TriangleAlert size={13} aria-hidden />,
    note: playbookNotes[p.slug],
  }));
  // The narrow composer's "+": the document, the case's playbooks and the model, in one menu.
  const current = models.find((x) => x.id === chosenModel) ?? defaultModel(models);
  const moreEntries: MenuEntry[] = [
    { id: "attach", label: attachLabel, icon: <Paperclip size={16} /> },
    ...(chip ? [{ heading: m.playbook, note: none ? noneLine : undefined,
                  items: [...(none ? changeType : playbookEntries).map((e) => (e === "-" || "heading" in e ? e : { ...e, id: `playbook:${e.id}` })),
                          ...(none ? [] : [languageRow.entry])] }] : []),
    ...(models.length > 1 ? [{ id: "model", label: m.model, meta: modelName(current?.id)?.family, submenu: models.map((x) => ({
      id: `model:${x.id}`, label: modelName(x.id)?.full ?? x.id,
      description: (x.loaded ? m.modelReady : m.modelLoadsWhenChosen) + (x.thinks ? ` · ${m.modelThinks}` : ""),
    })), selected: current ? `model:${current.id}` : undefined }] : []),
    // Fast or Thorough, with a model that can think (the dialog says why not for one that can't)
    ...(current?.thinks ? [{ id: "thinking", label: m.thinkingLabel, meta: thinking ? m.thorough : m.fast, submenu: [
      { id: "think:fast", label: m.fast, description: m.fastHint },
      { id: "think:thorough", label: m.thorough, description: m.thoroughHint },
    ], selected: thinking ? "think:thorough" : "think:fast" }] : []),
  ];
  const onMore = (id: string) => {
    if (id === "attach") picker.open();
    else if (id === "playbook:change-type") onChangeType?.();
    else if (id.startsWith("doclang:")) setDocLang(id.slice(8) as DocumentLanguageChoice);
    else if (id.startsWith("playbook:")) startPlaybook(id.slice(9));
    else if (id.startsWith("model:")) onChooseModel(id.slice(6));
    else if (id.startsWith("think:")) onThinking(id === "think:thorough");
  };
  // The start screen's "Work in a case": the most recent open cases, then a new one.
  const caseEntries: MenuEntry[] = workInCase ? [
    ...workInCase.cases.slice(0, CASES_IN_CHIP).map((c) => ({ id: `case:${c.id}`, label: `${c.reference} ${c.name}`, icon: <Folder size={16} /> })),
    ...(workInCase.onNew ? [...(workInCase.cases.length ? ["-" as const] : []), { id: "new", label: m.newCase, icon: <FolderPlus size={16} />, description: m.newCaseHint }] : []),
  ] : [];
  const onCaseChoice = (id: string) => {
    if (id === "new") workInCase?.onNew?.();
    else workInCase?.onChoose(workInCase.cases.find((c) => `case:${c.id}` === id)!);
  };

  // Ask about: beside the paperclip; on a narrow screen above the pill, full width, opening a sheet.
  const picker2 = askAbout && caseReference && (
    <DocumentPicker className="chip-about" narrow={compact} items={askAbout.items} selected={askAbout.selected}
                    onChange={askAbout.onChange} label={m.askAboutTitle} triggerLabel={m.askAboutLabel({ n: askAbout.selected.length })}
                    allLabel={m.askAboutEverything} allMeta={m.askAboutEverythingHint} countLabel={(n, total) => m.askAboutPicked({ n, total })}
                    chosenHeading={(n) => m.askAboutChosen({ n })} othersHeading={(q, n) => (q ? m.askAboutMatching({ q, n }) : null)}
                    searchLabel={m.askAboutSearch} doneLabel={m.askAboutDone}
                    action={{ label: m.askAboutUpload, description: m.askAboutUploadHint, onPress: () => picker.open() }}
                    trigger={<>
                      <Files size={14} aria-hidden />
                      <span className="chip-about-dim">{m.askAbout}</span>
                      <span className="chip-about-value">{askAbout.names.length === 0 ? m.askAboutAll
                        : askAbout.names.length === 1 ? askAbout.names[0] : m.askAboutCount({ n: askAbout.names.length })}</span>
                      <ChevronDown size={12} aria-hidden />
                    </>} />
  );
  // The cards sit inside the question box; on a narrow screen, where the box is one pill, above it.
  const cards = attachments.length > 0 && (
      <ul className="attachment-cards" aria-label={m.attachedDocuments}>
        {attachments.map((a) => <AttachmentCard key={a.key} a={a} onRemove={() => onRemoveAttachment(a.key)}
                                                onUseAsSource={onUseAsSource && (() => onUseAsSource(a.key))}
                                                onDelete={onDeleteAttachment && (() => onDeleteAttachment(a.key))}
                                                inCase={!!caseReference}
                                                onReplace={(files) => { onRemoveAttachment(a.key); onAttach(files); }} />)}
      </ul>
  );
  return (
    <div className="composer-wrap" ref={wrap}>
      {compact && picker2}
      {compact && cards}
      {/* The canvas's composer: the question on top, the tools under it (docs/design/chat-ui.md). On a
          narrow screen one pill: the question, "+" and send. */}
      <div className="composer" data-compact={compact || undefined}>
        {!compact && cards}
        <TextArea label={caseReference ? m.questionInCase({ ref: caseReference }) : m.yourQuestion} hideLabel value={text} onChange={setText} onKeyDown={onKey}
                  isReadOnly={locked}
                  placeholder={locked ? "" : busy ? m.keepTyping : placeholder ?? (caseReference ? m.askInCase({ ref: caseReference }) : m.askPlaceholder)} className="composer-field" />
        <div className="composer-tools">
          {compact ? <>
            {picker.input}
            <ActionMenu className="composer-more" aria-label={m.composerMore} menuLabel={m.composerMore} placement="top end"
                        entries={moreEntries} onAction={onMore}>
              <Plus size={18} aria-hidden />
            </ActionMenu>
          </> : <>
          {picker.input}
          <IconButton size="small" label={attachLabel} onPress={() => picker.open()}><Paperclip size={16} aria-hidden /></IconButton>
          {picker2}
          {workInCase && (
            <ActionMenu className="chip-work-in-case" aria-label={m.workInCaseMenu} menuLabel={m.workInCaseMenu} placement="bottom start"
                        entries={caseEntries} onAction={onCaseChoice}>
              <FolderPlus size={13} aria-hidden /> {m.workInCase}
            </ActionMenu>
          )}
          {chip && (
            <ActionMenu className="chip-playbook" aria-label={m.playbookChip} menuLabel={m.playbookMenu} placement="top start"
                        popoverClassName="playbook-menu"
                        header={<span className="ui-menu-eyebrow">{(caseType ? m.playbookMenuTitleType({ reference: caseReference ?? "", type: caseType }) : m.playbookMenuTitle({ reference: caseReference ?? "" }))}</span>}
                        note={none ? noneLine : undefined}
                        entries={none ? (changeType.length ? ["-" as const, ...changeType] : []) : [...playbookEntries, "-", languageRow.entry]}
                        onAction={(id) => (id === "change-type" ? onChangeType?.()
                          : id.startsWith("doclang:") ? setDocLang(id.slice(8) as DocumentLanguageChoice) : startPlaybook(id))}>
              <Route size={13} aria-hidden /> {m.playbook} <ChevronDown size={13} aria-hidden />
            </ActionMenu>
          )}
          <span className="composer-space" />
          <ModelPicker models={models} chosen={chosenModel} onChoose={onChooseModel} thinking={thinking} onThinking={onThinking} />
          </>}
          {busy && onStop
            ? <Button variant="plain" className="send-button" onPress={stop} aria-label={m.stop} title={m.stopTitle}>
                <Square size={12} fill="currentColor" strokeWidth={0} aria-hidden />
              </Button>
            : <Button variant="plain" className="send-button" onPress={send} isDisabled={!canSend} aria-label={m.send}
                      data-empty={!reason && !busy && !text.trim() ? true : undefined}>
                <ArrowUp size={16} strokeWidth={2.2} aria-hidden />
              </Button>}
        </div>
      </div>
      <p className="composer-hint caption" role="status" data-keeps-line>
        {/* Where answers come from (§5): only this case's documents, or a personal chat only you see. */}
        {reason ?? note ?? (waiting ? m.readingCountsLater : null) ?? (hint ? <><Lock size={12} aria-hidden /> {hint}</>
          : caseReference ? caseNote ?? (askAbout?.selected.length ? null : m.caseOnlyDocuments({ ref: caseReference })) : <><Lock size={12} aria-hidden /> {m.personalHint}</>)}
      </p>
    </div>
  );
}
