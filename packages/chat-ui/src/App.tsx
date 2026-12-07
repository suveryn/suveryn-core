/**
 * The chat application: owns all state and talks to the gateway (src/api.ts).
 *
 * - Nothing is shown before sign-in (App → SignIn); once signed in, Chat mounts.
 * - Server state (health, stored documents, upload jobs) is polled; uploads are tracked per
 *   attachment until their job is ready.
 * - Conversations are kept on the server, per user (suveryn-tracker#5, #251): it stores each
 *   question and answer as it answers, and the sidebar lists earlier ones to open again. Nothing is
 *   written to browser storage. Signing out asks whether to keep the history (the default) or
 *   delete it. Without the server's conversation store, nothing is asked until it is back.
 * - Cases (suveryn-tracker#10): the sidebar opens a case or the personal space; documents,
 *   uploads, conversations and questions are then that case's (the gateway checks the right),
 *   and switching starts a new chat there. The personal space is the user's own, as before cases.
 * - The sidebar (docs/design/chat-ui.md) lists conversations, cases and documents across every
 *   place at once; opening one of them goes to its place first. Pinned cases are the user's own
 *   choice (per user, on the server). The sidebar collapses to a rail, remembered in this browser.
 * - Each question goes to the conversation the server keeps, with the answer it follows and every document
 *   used so far in it that still exists; the server reads the model the earlier turns it stored (#251).
 * - Answers stream in as deltas; on an error event the partial text is discarded (the gateway's
 *   contract) and the turn shows an error instead.
 */
import {
  ChevronDown, CircleAlert, CloudOff, Ellipsis, Eye, FileText, Folder, FolderKey, FolderPlus, Lock, LogIn, Menu, MessageSquare,
  RotateCw, ScrollText, Share2, SlidersHorizontal, Trash, UsersRound
} from "lucide-react";
import icon from "./brand/suveryn-icon.svg";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  cancelJob, deleteDocument, documentConversations, getHealth, isArchiveUpload, listDocuments, askInConversation, uploadDocument,
  getMe, ME_CHANGED, listModels, onSignedOut, signIn, signOut, type Health, type Job, type Me, type ModelInfo, type StoredDocument,
  type AnswerHandlers, type Citation, type ConversationSummary, listConversations, getConversation, deleteConversation,
  deleteAllConversations, getMyUsage, listCases, listCasesOverview, deleteCase, getCase, closeCase, type Case, type CaseOverview, type DocumentLanguageChoice, type Member,
  listMembers, departedNames, shareConversation, confirmAsSource, saveTurnAsDocument, documentContent, listAllConversations, listAllDocuments, pinCase, pinConversation, casePlaybooks, startRun, type PlaybookInfo, type Run, type RunSummary, activeRuns as activeRuns_, caseRuns, listAdminPlaybooks, getBackups,
  HttpError,
} from "./api";
import { Lockup } from "./components/Brand";
import { CloseCaseDialog, DeleteCaseDialog, NewCaseDialog } from "./components/CaseDialogs";
import { caseTypeLabel, useCaseTypes } from "./lib/caseTypes";
import { conversationMenu, MoveConversationDialog, RenameConversationDialog } from "./components/ConversationDialogs";
import { AccessLogDialog, CaseFaces, MembersDialog, roleLabel } from "./components/CaseMembers";
import { AvatarDialog } from "./components/AvatarDialog";
import { OfflineBar } from "./components/OfflineBar";
import { BackupBar } from "./components/BackupBar";
import { backupAttention, type BackupAttention } from "./lib/backups";
import { afterCheck, archiveCards, attachmentFromJob, cardForStored, checkJobs, documentsChanged, readToChoose, removal, uploadsToCheck,
         usedAsSource } from "./lib/uploads";
import { CaseState } from "./components/CaseState";
import { factsCountText, RunPanel, RunSourcePanel, runStatusWord, RunThread, runChipText, lastRunLine, useRun, waitsFor, type RunPanelView } from "./components/RunConversation";
import { Composer } from "./components/Composer";
import { DeleteDocumentDialog } from "./components/DeleteDocumentDialog";
import { AssistantMessage, SourcePanel, UserMessage, type AnswerVersions, type OpenSource, type SaveToCase } from "./components/Messages";
import { savedWord } from "./lib/saved";
import { afterDelete, citingCheck, deleteRefusal, saveState } from "./lib/documentActions";
import { asksBeforeSignOut, inAnotherPlace, liveRunInstead, memberName, needsCaseOpen, pinHintDue, reopened, runIsLive,
         runPlaybook as playbookOfRun } from "./lib/navigation";
import { inTurn } from "./lib/turns";
import { LanguagePicker } from "./components/LanguagePicker";
import { SearchView } from "./components/ListViews";
import { CasesOverview, ConversationsOverview, DocumentsOverview } from "./components/Overviews";
import { ConfidentialBand } from "./components/ConfidentialBand";
import { SettingsDialog } from "./components/SettingsDialog";
import { Sidebar, type AllDocument, type CaseAction, type SideView } from "./components/Sidebar";
import { SignOutDialog } from "./components/SignOutDialog";
import { UsageView } from "./components/UsageView";
import { AdminView, type AdminPage } from "./components/Admin";
import { today } from "./lib/usage";
import { answerStored, conversationTitle, documentLookup, listedTitle, newConversationId, savedConversation } from "./lib/conversations";
import { answeredAgain, asked as asked_, NO_CONVERSATION, readAgain, regenerating, shownOf, switchedTo, versionsOf, without,
         type Conversation } from "./lib/versions";
import { originKind } from "./lib/origin";
import { afterDeletion } from "./lib/questionDocuments";
import { answerPatch, canRegenerate, conversationDocuments, failureKind, questionFor, toFollow, withStored } from "./lib/ask";
import { cameBackFailed, clearRedirect, signedOutStep } from "./lib/signin";
import { REPORT_EVERY_MS, reportClock } from "./lib/clock";
import { lang, locale, t, useLang, useT } from "./i18n";
import { playbookWords } from "./lib/playbooks";
import { databaseDown } from "./lib/health";
import { ActionMenu, Button, Drawer, I18nProvider, IconButton, InlineNotice, NARROW, useMedia } from "./ui";
import { isReady, staysInComposer, type AssistantTurn, type Attachment, type Chosen, type Turn, type UserTurn } from "./types";
import { choosable, pickMeta, stillThere } from "./lib/askAbout";
import type { ConversationAction } from "./lib/conversationActions";
import { watermark, WatermarkContext } from "./lib/watermark";
import { thinkingDefault } from "./lib/thinking";
import { Unreachable } from "./lib/gateway";
import { afterRefresh, besideRetry, failureOf, messageKept } from "./lib/messages";
import { type Failure, FailureBanner, FailureNotice, failureText, said } from "./components/FailureNotice";
import { worded } from "./lib/listed";
import type { StoreStatus } from "./generated/gateway";

const TAGLINE = "AI for work that can't leave the premises"; // English in every language, as on the website
const SIDEBAR_KEY = "suveryn.sidebar";  // "collapsed" when the rail is chosen (this browser only)
const FULL_WIDTH = new Set(["conversations", "cases", "documents", "admin"]);
const readCollapsed = () => { try { return localStorage.getItem(SIDEBAR_KEY) === "collapsed"; } catch { return false; } };
// The five-pinned hint shows once in this browser (docs/design/chat-ui.md §3); without storage, once per page.
const PIN_HINT_KEY = "suveryn.pinHint";
let pinHintSeen = false;
const pinHintShown = () => { try { return pinHintSeen || localStorage.getItem(PIN_HINT_KEY) === "shown"; } catch { return pinHintSeen; } };
const rememberPinHint = () => { pinHintSeen = true; try { localStorage.setItem(PIN_HINT_KEY, "shown"); } catch { /* this page only */ } };
let counter = 0;
// Unique across page loads too: turns of a reopened conversation keep the ids they were saved with.
/** An attachment as its upload job says it is now. An upload that carries sūveryn's own export mark is
 *  read but waits for the person's choice before it is a source (docs/design/chat-ui.md §6): never
 *  blocked, never used unasked. */
const nextId = () => `t${Date.now().toString(36)}-${++counter}`;
const HEALTH_EVERY = 10_000;
const MODELS_EVERY = 60_000;

/**
 * Sign-in gate. Signed out on arrival (first visit, after signing out): straight to Keycloak's
 * login page, in the interface language (lib/signin.ts). The sign-in screen shows only when a
 * session ends while working (any API call answering 401), when sign-in is unavailable, or when a
 * sign-in didn't complete. The chat itself only mounts when signed in.
 */
const LIVE_RUN: RunSummary["status"][] = ["reading", "waiting", "paused"];

export default function App() {
  const [me, setMe] = useState<Me | null | undefined>(undefined); // undefined: still checking
  const [ended, setEnded] = useState(false);
  const [unavailable, setUnavailable] = useState<string | null>(null);
  const [stuck, setStuck] = useState(false); // came back signed out right after a redirect
  const [failed, setFailed] = useState(false); // sent back by the gateway: signing in didn't work (lib/signin.ts)

  useEffect(() => {
    onSignedOut(() => { setEnded(true); setMe(null); });
    const cameBack = cameBackFailed();
    getMe().then(async (user) => {
      if (user) { clearRedirect(); setMe(user); return; }
      // The sign-in service keeps its accounts in the same PostgreSQL: with that down, its login page
      // only shows an error of its own. Said here instead, in the person's language (Pod check of cbccd38).
      // The words beside the screen's own Try again button, which says that part (suveryn-tracker#312).
      if (databaseDown(await getHealth())) { setUnavailable(besideRetry(t().messages["system.database_unavailable"], { code: "system.database_unavailable" }, t())); setMe(null); return; }
      const step = signedOutStep(cameBack);
      if (step === "go") signIn();
      else if (step === "failed") { setFailed(true); setMe(null); }  // say so and wait for the person
      else if (step === "stuck") { setStuck(true); setMe(null); } // "started": already leaving, render nothing
    }).catch((e: Error) => { setUnavailable(besideRetry(e.message, failureOf(e), t())); setMe(null); });
  }, []);
  // The appliance's clock against this PC's, while someone is signed in (lib/clock.ts): once, then every hour.
  const signedIn = !!me;
  useEffect(() => {
    if (!signedIn) return;
    reportClock();
    const timer = setInterval(reportClock, REPORT_EVERY_MS);
    return () => clearInterval(timer);
  }, [signedIn]);
  useT(); // re-render on a language change, so React Aria's numbers and dates follow it
  if (me === undefined) return null; // checking, or on the way to the login page
  return (
    <I18nProvider locale={locale()}>
      {me === null ? <SignIn ended={ended} unavailable={unavailable} stuck={stuck} failed={failed} /> : <Chat me={me} onMe={setMe} />}
    </I18nProvider>
  );
}

function SignIn({ ended, unavailable, stuck, failed }: { ended: boolean; unavailable: string | null; stuck: boolean; failed: boolean }) {
  const m = useT();
  return (
    <main className="signin">
      <Lockup />
      <h1>{TAGLINE}</h1>
      {ended && <InlineNotice icon={<CircleAlert size={14} />}>{m.sessionEnded}</InlineNotice>}
      {stuck && !ended && <InlineNotice icon={<CircleAlert size={14} />}>{m.signInIncomplete}</InlineNotice>}
      {/* a failure the page words itself: the notices' rule draws it, as a refusal (suveryn-tracker#94, #156) */}
      {failed && !ended && !unavailable && <FailureNotice failure={m.signInWayBackFailed} />}
      {unavailable
        ? <>
            {/* sign-in is down: calm, it isn't the person's doing (suveryn-tracker#156) */}
            <InlineNotice icon={<CloudOff size={14} />} status>{m.signInUnavailable({ why: unavailable })}</InlineNotice>
            <p className="caption">{m.signInWhenDown}</p>
            <Button variant="primary" onPress={() => window.location.reload()}><RotateCw size={16} aria-hidden /> {m.signInTryAgain}</Button>
          </>
        : <Button variant="primary" onPress={signIn}><LogIn size={16} aria-hidden /> {m.signIn}</Button>}
      <p className="caption">{m.signInCaption}</p>
      <LanguagePicker />
    </main>
  );
}

function Chat({ me, onMe }: { me: Me; onMe: (me: Me) => void }) {
  const m = useT();
  const language = useLang();
  const caseTypes = useCaseTypes();  // the server's list (suveryn-tracker#229)
  const [health, setHealth] = useState<Health | null>(null);
  const [models, setModels] = useState<ModelInfo[]>([]);
  const [chosenModel, setChosenModel] = useState<string | null>(null); // null: the appliance default
  const [thinking, setThinking] = useState(thinkingDefault);  // *Thorough* for this conversation (§5)
  const [documents, setDocuments] = useState<StoredDocument[]>([]);
  const [jobs, setJobs] = useState<Job[]>([]);
  // The open conversation: every turn this page knows (the server keeps it as a tree), and the last one shown;
  // ``turns`` is the branch shown, worked out from them (lib/versions.ts, board 81).
  const [conversation, setConversation] = useState<Conversation>(NO_CONVERSATION);
  const turns = useMemo(() => shownOf(conversation), [conversation]);
  // A change to turns by their id, shown or not (an answer as it is written, a document read or deleted).
  const changeTurns = (change: (ts: Turn[]) => Turn[]) => setConversation((c) => ({ ...c, turns: change(c.turns) }));
  // After a switch (board 81): the new number said once, and the focus kept on an arrow, the other one if the one
  // pressed is now disabled at its end. The answer's actions may be drawn anew, so both are done from here.
  const [versionSaid, setVersionSaid] = useState("");
  const focusArrow = useRef<{ of: string; which: 0 | 1 } | null>(null);
  useEffect(() => {
    const want = focusArrow.current;
    if (!want) return;
    focusArrow.current = null;
    const arrows = [...document.querySelectorAll<HTMLButtonElement>(`[data-versions-of="${CSS.escape(want.of)}"] button`)];
    (arrows[want.which]?.disabled ? arrows[1 - want.which] : arrows[want.which])?.focus();
  }, [turns]);
  const [pending, setPending] = useState<Attachment[]>([]); // attachments for the next message
  const uploads = useRef(new Map<string, AbortController>());  // uploads still being sent, by card
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<Failure>(null);
  // A refresh the screen makes by itself (a list read again, the running playbooks every 15 s) that failed
  // (suveryn-tracker#272): the connection check when the gateway can't be reached, else its words in the line
  // above the conversation, said once; what the screen shows stays. The line goes once every refresh that failed
  // works again (lib/messages.ts, afterRefresh).
  const problemNow = useRef(problem);
  problemNow.current = problem;
  const refreshLine = useRef<{ own: string | null; failing: string[] }>({ own: null, failing: [] });
  const refreshed = (name: string, failure: Error | null) => {
    if (failure instanceof Unreachable) setChecks((c) => c + 1);
    // the line above the conversation is compared by its words: a refresh's own line is a sentence
    const shown = problemNow.current == null ? null : failureText(problemNow.current);
    const line = afterRefresh({ shown, ...refreshLine.current }, name, failure, t());
    refreshLine.current = { own: line.own, failing: line.failing };
    // a refresh's own line keeps what failed behind its words, so it reads by what the person can do (#156)
    const next = line.shown !== null && failure !== null && line.shown === line.own ? said(failure, line.shown) : line.shown;
    if (line.shown !== shown) { problemNow.current = next; setProblem(next); }
  };
  /** Read `name` again and use what comes back; a failure is said, and the line goes when it works again. */
  const refresh = <T,>(name: string, read: Promise<T>, use: (value: T) => void): Promise<void> =>
    read.then(use).then(() => refreshed(name, null),
                        (e: unknown) => refreshed(name, e instanceof Error ? e : new Error(String(e))));
  // Who the person is changed on the appliance (the office's name, saved in Administration › Settings): read again.
  useEffect(() => {
    const again = () => { refresh("me", getMe(), (user) => { if (user) onMe(user); }); };
    window.addEventListener(ME_CHANGED, again);
    return () => window.removeEventListener(ME_CHANGED, again);
  }, []);
  const [conversationId, setConversationId] = useState(newConversationId);
  const conversationIdNow = useRef(conversationId);  // the open one, for what comes back after a wait
  conversationIdNow.current = conversationId;
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [askingSignOut, setAskingSignOut] = useState(false);
  const [view, setView] = useState<"chat" | "usage" | "admin" | SideView>("chat");
  const narrow = useMedia(NARROW);
  const [drawer, setDrawer] = useState(false);
  // The Conversations and Documents overviews' case filter: "all" from the column, a case's id from
  // its count in the Cases overview, from the case itself or from an answer saved there (docs/design/chat-ui.md §4).
  const [overviewFilter, setOverviewFilter] = useState("all");
  const [overviewCases, setOverviewCases] = useState<CaseOverview[] | null>(null);
  const [savedHere, setSavedHere] = useState<Set<string>>(new Set());  // answers saved during this visit: Undo is offered
  // Ask about (docs/design/chat-ui.md §10): the documents this conversation's questions are about, in a
  // case; none: the whole case. ``aboutGone``: the chosen ones all left the case.
  const [about, setAbout] = useState<Chosen[]>([]);
  const [aboutGone, setAboutGone] = useState(false);
  useEffect(() => { if (view !== "documents" && view !== "conversations") setOverviewFilter("all"); }, [view]);
  const showOverview = (v: "documents" | "conversations", filter = "all") => { setOverviewFilter(filter); setView(v); };
  const [adminPage, setAdminPage] = useState<AdminPage | undefined>(undefined);  // undefined: Status, or the menu when narrow
  const [adminGone, setAdminGone] = useState(false);  // removed their own administrator rights: Administration closes
  const [collapsed, setCollapsedState] = useState(readCollapsed);
  const setCollapsed = (c: boolean) => { setCollapsedState(c); try { localStorage.setItem(SIDEBAR_KEY, c ? "collapsed" : "expanded"); } catch { /* this page only */ } };
  // Board G06 to G08 and the B boards: a full-width page (Conversations, Cases, Documents, Administration) shows
  // the column as the rail, so the page gets the width. It comes from the view, not from the person's choice
  // (suveryn.sidebar stays as they set it); opening the column there opens it on that page only.
  const [columnHere, setColumnHere] = useState<string | null>(null);
  useEffect(() => { setColumnHere(null); }, [view]);
  const [showSettings, setShowSettings] = useState(false);
  const [allConversations, setAllConversations] = useState<ConversationSummary[]>([]);  // the user's own, everywhere, and colleagues' shared ones
  const [allDocuments, setAllDocuments] = useState<AllDocument[]>([]);                 // everything they may see
  const [playbooks, setPlaybooks] = useState<PlaybookInfo[]>([]);                      // the open case's
  // the case and type they were read for: the chip waits for them, and a new type reads them again (board 80)
  const [playbooksFor, setPlaybooksFor] = useState<string | null>(null);
  const [activeRuns, setActiveRuns] = useState<Record<string, RunSummary>>({});         // the live playbook run per case (the chip)
  const [runsHere, setRunsHere] = useState<RunSummary[]>([]);                         // the open case's runs, newest first (the playbook menu)
  const [activePlaybooks, setActivePlaybooks] = useState<number | null>(null);         // administrators: how many are on
  const [tokensToday, setTokensToday] = useState<number | null>(null); // null: usage not available
  const [cases, setCases] = useState<Case[]>([]);
  const [currentCase, setCurrentCase] = useState<Case | null>(null); // null: the personal space
  const [newCase, setNewCase] = useState(false);
  const [deletingCase, setDeletingCase] = useState(false);
  const [renaming, setRenaming] = useState<ConversationSummary | null>(null);  // the conversation menu's dialogs (§4)
  const [moving, setMoving] = useState<ConversationSummary | null>(null);
  const [pinHint, setPinHint] = useState(false);
  const [closingCase, setClosingCase] = useState(false);
  const [showMembers, setShowMembers] = useState(false);
  // the case's settings opened at a section (board 80): the band's Change access, the playbook menu's Change the case type
  const [settingsAt, setSettingsAt] = useState<"type" | "access" | null>(null);
  const openSettings = (at: "type" | "access" | null = null) => { setSettingsAt(at); setShowMembers(true); };
  const [showAvatar, setShowAvatar] = useState(false);
  const [avatar, setAvatar] = useState<string | null>(me.avatar ?? null);  // the picture's ETag; null: initials
  const self: Me = { ...me, avatar };
  const [showLog, setShowLog] = useState(false);
  const [caseMembers, setCaseMembers] = useState<Member[]>([]);  // the open case's members (stage 4), for its header
  // A deleted account keeps its name with what it did in the case (decision, 29 October).
  const [departed, setDeparted] = useState<Record<string, string>>({});
  const names = useMemo(() => new Map([...Object.entries(departed), ...caseMembers.map((x) => [x.user, x.name || x.username] as [string, string])]),
                        [caseMembers, departed]);
  // The Documents overview names who added each document, a deleted account's too (round 2, finding 5).
  useEffect(() => { if (view === "documents") refresh("departed", departedNames(), setDeparted); }, [view]);
  // The source open in the panel beside the conversation (docs/design/chat-ui.md §5): which answer, which source.
  const [source, setSource] = useState<(OpenSource & { turnId: string }) | null>(null);
  const caseId = currentCase?.id ?? null;
  // A playbook run open as a conversation (docs/design/playbooks.md, "The chat UI"), and its facts panel.
  const [openRunId, setOpenRunId] = useState<string | null>(null);
  const [runPanel, setRunPanel] = useState<RunPanelView | null>(null);
  const runPanelOpener = useRef<HTMLElement | null>(null);  // focus goes back here when the panel closes
  const { run: openRun, setRun: setOpenRun, error: runError } = useRun(caseId, openRunId);
  // The open run as it stands now, in the case's runs: the playbook menu's line follows it at once (a run just
  // confirmed reads "Last: today, done", not "Running" until the next read of the list; e2e run 42386404733).
  useEffect(() => {
    if (!openRun) return;
    const { turns: _t, facts: _f, steps: _s, checks: _c, playbook: _p, requested: _r, warnings: _w, ...summary } = openRun;
    setRunsHere((rs) => (rs.some((x) => x.id === openRun.id)
      ? rs.map((x) => (x.id === openRun.id ? { ...x, ...summary } : x))
      : openRun.case_id === caseId ? [summary, ...rs] : rs));
  }, [openRun, caseId]);
  const openCaseId = useRef(caseId);
  openCaseId.current = caseId;
  // What the signed-in user is in the open case: a member's role, "reader" for a colleague in an
  // office-wide appliance, or null for an administrator who only sees the case exists.
  const role = currentCase?.my_role ?? null;
  const caseType = currentCase?.type ?? null;  // a changed type reads the case's playbooks again
  const closed = currentCase?.state === "closed";
  // The open conversation as the sidebar lists it: someone else's shared one is read-only (stage 4).
  // Also from the list of everything: a colleague's conversation shared since the case's list was read
  // is opened from the overview before that list has it (Pod check of 470b9da: it opened editable).
  const current = openRunId
    ? conversations.find((c) => c.run_id === openRunId) ?? allConversations.find((c) => c.run_id === openRunId)
    : conversations.find((c) => c.id === conversationId) ?? allConversations.find((c) => c.id === conversationId);
  const readOnly = !!current && !!current.owner && current.owner !== (me.sub ?? "");
  const canShare = !openRunId && !!currentCase && !closed && !readOnly && (role === "contributor" || role === "manager") && turns.length > 0;
  const manages = role === "manager";
  const contributes = role === "contributor" || role === "manager";
  const administers = currentCase !== null && role === null && (me.admin ?? false);
  // A strictly confidential case's watermark, made at the moment of each export (lib/watermark.ts, §11).
  const markNow = () => watermark(currentCase, me.name || me.username, m, locale());
  // The person can't ask here at all: the question box is read-only, without Ask about.
  const locked = readOnly || closed || (!!currentCase && role === "reader") || administers;
  const readerHere = !!currentCase && role === "reader" && !closed && !readOnly && !administers;
  const abort = useRef<AbortController | null>(null);
  const stopped = useRef(false);  // the person pressed Stop: the abort keeps what was written
  const endRef = useRef<HTMLDivElement>(null);

  const documentsReady = health?.documents.status === "ready";
  const historyReady = health?.history?.status === "ready";
  const casesReady = health?.cases?.status === "ready";

  // ---------------------------------------------------------------- server state
  const refreshDocuments = useCallback(async () => {
    await refresh("documents", listDocuments(caseId), (r) => { setDocuments(r.documents); setJobs(r.jobs); });
  }, [caseId]);

  // The server's health, every HEALTH_EVERY ms; *Try now* (the server-unreachable bar) checks at once.
  // ``reachable`` is false only after a check found nothing: not while the first one runs.
  const [checks, setChecks] = useState(0);
  const [reachable, setReachable] = useState(true);
  const [nextCheck, setNextCheck] = useState(0);
  const checkNow = () => setChecks((c) => c + 1);
  const modelsReadAt = useRef(0);
  const reachableRef = useRef(false);
  useEffect(() => {
    let alive = true;
    (async () => {
      const h = await getHealth();
      if (!alive) return;
      setHealth(h);
      setReachable(h !== null);
      // The model list once a minute, not with every health check (VM regression e0f2e26, question 6); at once
      // when the server comes back or the list is still empty.
      if (h !== null && (Date.now() - modelsReadAt.current > MODELS_EVERY || !reachableRef.current)) {
        modelsReadAt.current = Date.now();  // tried: a failure waits for the next minute, never asks again at once
        await refresh("models", listModels(), (m) => { if (alive) setModels(m); });
      }
      reachableRef.current = h !== null;
    })();
    setNextCheck(Date.now() + HEALTH_EVERY);
    const t = setTimeout(checkNow, HEALTH_EVERY);
    return () => { alive = false; clearTimeout(t); };
  }, [checks]);

  useEffect(() => { if (documentsReady && !administers) refreshDocuments(); }, [documentsReady, refreshDocuments, administers]);
  // In a case, the case's documents are read again every 30 seconds while the page is visible, and when it
  // is shown again: a colleague's upload or deletion reaches the header's count and the next question
  // (Pod check of 7ce3f27: the count stayed at 0 until a reload).
  useEffect(() => {
    if (!caseId || !documentsReady || administers) return;
    const again = () => { if (document.visibilityState === "visible") refreshDocuments(); };
    const t = setInterval(again, 30_000);
    window.addEventListener("focus", again);
    document.addEventListener("visibilitychange", again);
    return () => { clearInterval(t); window.removeEventListener("focus", again); document.removeEventListener("visibilitychange", again); };
  }, [caseId, documentsReady, administers, refreshDocuments]);

  const refreshConversations = useCallback(async () => {
    await refresh("conversations", listConversations(caseId), setConversations);
    await refresh("allConversations", listAllConversations(), setAllConversations);
  }, [caseId]);
  useEffect(() => { if (historyReady && !administers) refreshConversations(); }, [historyReady, refreshConversations, administers]);
  useEffect(() => { if (documentsReady) refresh("allDocuments", listAllDocuments(), setAllDocuments); }, [documentsReady, documents, caseId]);

  // Every case the user may see, open and closed: the sidebar's rows and its pinned cases.
  const refreshCases = useCallback(async () => {
    await refresh("cases", listCases(true), setCases);
  }, []);
  useEffect(() => { if (casesReady) refreshCases(); }, [casesReady, refreshCases]);
  // The overviews' cases, with their members and last activity: read again whenever one is opened
  // and when the cases change. Until then (or if it fails) the plain list, without members.
  const inOverview = view === "cases" || view === "conversations" || view === "documents";
  useEffect(() => {
    if (!casesReady || !inOverview) return;
    listCasesOverview().then(setOverviewCases).catch(() => setOverviewCases(null));
  }, [casesReady, inOverview, cases]);
  // The documents and conversations, read again whenever an overview is opened: a colleague's upload,
  // shared conversation or saved answer appears without reloading the page (Pod check of 5e9a539).
  useEffect(() => {
    if (!inOverview) return;
    if (documentsReady) refresh("allDocuments", listAllDocuments(), setAllDocuments);
    if (historyReady && !administers) refresh("allConversations", listAllConversations(), setAllConversations);
  }, [inOverview, view, documentsReady, historyReady, administers]);

  // Administrators: backups that need attention, a bar outside the Backups page (read again on returning
  // to the chat, at most every ten minutes).
  const [backupReason, setBackupReason] = useState<BackupAttention | null>(null);
  const [backupBarDismissed, setBackupBarDismissed] = useState(false);
  const backupsReadAt = useRef(0);
  useEffect(() => {
    if (!me.admin || view !== "chat" || Date.now() - backupsReadAt.current < 600_000) return;
    backupsReadAt.current = Date.now();
    getBackups().then((s) => setBackupReason(backupAttention(s))).catch(() => setBackupReason(null));
  }, [me.admin, view]);

  // Administrators: the account menu says how many playbooks are on (read again on returning to the chat).
  useEffect(() => {
    if (!me.admin || view !== "chat") return;
    listAdminPlaybooks().then((ps) => setActivePlaybooks(ps.filter((x) => x.active !== false).length)).catch(() => setActivePlaybooks(null));
  }, [me.admin, view]);

  // The open case's playbooks (docs/design/playbooks.md): the composer's chip; none in the personal
  // space. Read again on returning to the chat: an administrator may just have switched one off.
  useEffect(() => {
    if (view !== "chat") return;
    if (!caseId || role === null) { setPlaybooks([]); setPlaybooksFor(null); return; }
    const key = `${caseId} ${caseType}`;
    casePlaybooks(caseId).then((ps) => { setPlaybooks(ps); setPlaybooksFor(key); }).catch(() => { setPlaybooks([]); setPlaybooksFor(null); });
  }, [caseId, caseType, role, view]);

  // The live run per case (docs/design/playbooks.md, "A running playbook is visible"): the chip on the
  // case lists and the line under the case header. Read when the view changes and when a case opens,
  // then every so often, so a colleague's run shows up without a reload.
  useEffect(() => {
    if (view === "admin") return;
    let stopped = false;
    const load = () => {
      refresh("runs", activeRuns_(), (r) => { if (!stopped) setActiveRuns(r); });
      if (caseId) refresh("caseRuns", caseRuns(caseId), (r) => { if (!stopped) setRunsHere(r); });
      else setRunsHere([]);
    };
    load();
    const t = window.setInterval(load, 15_000);
    return () => { stopped = true; window.clearInterval(t); };
  }, [view, caseId]);

  // The sidebar's usage counter: today's own tokens, refreshed after each answer.
  useEffect(() => {
    if (busy) return;
    getMyUsage(today(new Date()).start).then((r) => setTokensToday(r.totals.total_tokens)).catch(() => setTokensToday(null));
  }, [busy]);

  // Poll uploads that are still being read, in the composer and in the conversation.
  useEffect(() => {
    const open = uploadsToCheck(pending, turns);
    if (open.length === 0) return;
    const t = setTimeout(async () => {
      // A job the server no longer knows comes back as "lost": its card says the page lost track of the
      // upload, instead of "reading" for ever (lib/uploads.ts).
      const checked = await checkJobs(open.map((a) => a.jobId!));
      const apply = (a: Attachment): Attachment => afterCheck(m, a, checked);
      // A job cancelled (here, or in another tab) leaves the composer.
      setPending((p) => p.map(apply).filter((a) => a.status !== "cancelled"));
      changeTurns((ts) => ts.map((t) => (t.role === "user" ? { ...t, attachments: t.attachments.map(apply) } : t)));
      if (documentsChanged(checked)) refreshDocuments();
    }, 1500);
    return () => clearTimeout(t);
  }, [pending, turns, refreshDocuments, m]);

  useEffect(() => { endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" }); }, [turns]);

  // ---------------------------------------------------------------- derived
  // Documents used so far in this conversation, leaving out any deleted since (a reopened conversation
  // may name documents that are gone; asking about them would fail).
  const conversationDocs = useMemo(() => conversationDocuments(turns, documents, documentsReady), [turns, documents, documentsReady]);
  const filenames = useMemo(() => new Map(documents.map((d) => [d.id, d.filename])), [documents]);
  // A document's name as this page knows it: in the place open, or anywhere the person may look; none when deleted.
  const documentName = (id: string) => filenames.get(id) ?? allDocuments.find((d) => d.id === id)?.filename;
  // The same, the whole document: what its reading noticed, for a sent file's line in a reopened conversation (#314).
  const documentOf = useMemo(() => documentLookup<StoredDocument>(documents, allDocuments), [documents, allDocuments]);
  const present = useMemo(() => new Set(documents.map((d) => d.id)), [documents]);  // a fact's source may since be deleted

  const disabledReason =
    !reachable ? m.offlineSend :
    health === null ? m.serverUnreachable :
    health.backend.status === "loading" ? m.modelStarting :
    health.status !== "ok" ? m.modelUnavailable :
    readOnly ? m.sharedReadOnly({ name: names.get(current!.owner!) || current!.owner! }) :
    closed ? m.caseIsClosed :
    currentCase && role === "reader" ? m.readerCantAsk :
    // the server keeps every turn as it answers (#251): with its conversation store down, nothing is asked
    !historyReady ? m.historyFailed : null;

  // ---------------------------------------------------------------- actions
  const attachFiles = async (files: File[]) => {
    for (const file of files) {
      const key = nextId();
      const abort = new AbortController();
      uploads.current.set(key, abort);
      setPending((p) => [...p, { key, filename: file.name, status: "uploading" }]);
      try {
        // Refused by the rate limit: wait the gateway's time and send it again (lib/turns.ts), the card uploading.
        const job = await inTurn(() => uploadDocument(file, (fraction) =>
          setPending((p) => p.map((a) => (a.key === key ? { ...a, progress: fraction } : a))), caseId, abort.signal),
          () => setPending((p) => p.map((a) => (a.key === key ? { ...a, progress: undefined } : a))), abort.signal);
        if (isArchiveUpload(job)) {
          // The archive's card becomes a card per document in it, and one per file left out, saying why.
          const cards = archiveCards(m, job, nextId);
          setPending((p) => p.flatMap((a) => (a.key === key ? cards : [a])));
        } else {
          setPending((p) => p.map((a) => (a.key === key ? attachmentFromJob(m, { ...a, jobId: job.id }, job) : a)));
        }
        refreshDocuments();
      } catch (e) {
        if ((e as Error).name === "AbortError") continue;  // cancelled while it was sent: its card is gone
        // Refused on arrival (a file sūveryn doesn't read, or too large; a full queue only after waiting its turns): not added, rather than unreadable.
        setPending((p) => p.map((a) => (a.key === key ? { ...a, status: "failed", notAdded: true, error: (e as Error).message } : a)));
      } finally {
        uploads.current.delete(key);
      }
    }
  };
  // The card's × (docs/design/chat-ui.md §5): a document still on its way or being read is cancelled
  // (the upload stopped, or the server's job); one that is read only leaves this question.
  const removeAttachment = (key: string) => {
    const a = pending.find((x) => x.key === key);
    setPending((p) => p.filter((x) => x.key !== key));
    if (!a) return;
    const { stop, unchoose } = removal(a);
    if (unchoose) setAbout((c) => c.filter((x) => x.documentId !== unchoose));  // out of this question
    if (stop === "upload") uploads.current.get(key)?.abort();
    else if (stop === "job") cancelJob(a.jobId!).then(refreshDocuments).catch((e: unknown) => setProblem(e));
  };

  const addDocument = (d: StoredDocument) => {
    // In a case a document is chosen under Ask about rather than attached (§10: choosing is one thing).
    if (caseId) { choose(d); return; }
    if (pending.some((a) => a.documentId === d.id)) return;
    setPending((p) => [...p, cardForStored(m, d, nextId())]);
  };

  const choose = (d: { id: string; filename: string }) => {
    setAboutGone(false);
    setAbout((c) => (c.some((x) => x.documentId === d.id) ? c : [...c, { documentId: d.id, filename: d.filename }]));
  };
  // In a case, an upload is chosen as soon as it is read (§10: "it is chosen right away").
  useEffect(() => {
    if (!caseId) return;
    for (const d of readToChoose(pending, about)) choose(d);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pending, caseId]);
  // A chosen document that left the case leaves the choice; with none left, the whole case again.
  useEffect(() => {
    if (!caseId || !documentsReady || about.length === 0) return;
    const next = stillThere(about, documents);
    if (next.about.length !== about.length) { setAbout(next.about); setAboutGone(next.gone); }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [documents]);

  // An upload that looks like sūveryn's own output (docs/design/chat-ui.md §6): the person decides.
  const useNoticedAsSource = async (key: string) => {
    const a = pending.find((x) => x.key === key);
    if (!a?.documentId) return;
    try {
      await confirmAsSource(a.documentId, caseId);
      setPending((p) => p.map((x) => (x.key === key ? usedAsSource(x) : x)));
      refreshDocuments();
    } catch (e) { setProblem(said(e, m.useAsSourceFailed({ why: (e as Error).message }))); }
  };
  const deleteNoticed = async (key: string) => {
    const a = pending.find((x) => x.key === key);
    if (!a) return;
    // a card that couldn't be read stored nothing: deleting it only takes it away
    if (!a.documentId) { setPending((p) => p.filter((x) => x.key !== key)); return; }
    try {
      await deleteDocument(a.documentId, "clean", caseId);
      setPending((p) => p.filter((x) => x.key !== key));
      refreshDocuments();
    } catch (e) { setProblem(said(e, m.deleteDocumentFailed({ file: a.filename, why: failureText(e) }))); }
  };

  // ``again``: Regenerate asks the last question once more, with the documents it had.
  // The case's documents read again (and shown), or null if they can't be read.
  const documentsNow = async (): Promise<StoredDocument[] | null> => {
    try {
      const now = (await listDocuments(caseId)).documents;
      setDocuments(now);
      return now;
    } catch { return null; }
  };

  // ``fresh``: the case's documents just read again, for the one retry after a colleague deleted one.
  // A question in a saved conversation follows the answer shown last (``after``, its seq; #251). The server says the
  // number of each turn it stores as it answers (event ``stored``); an answer stopped before it was stored is stored as
  // the connection closes, and found by the question it answers, never guessed by its place (review of step 3a).
  const answerFollowed = async (ts: Turn[]): Promise<{ after?: number }> => {
    for (let next = toFollow(ts); next; next = "lookUp" in next ? toFollow(next.otherwise) : null) {
      if ("after" in next) return { after: next.after };
      const found = await answerStored(readConversation, next.lookUp);
      if (found) return { after: found.answer };
    }
    return {};
  };
  const readConversation = async () => (await getConversation(conversationId)).turns;

  // ``question``: Regenerate, the question already shown, answered again; ``asking``: the server's number for it, which
  // the server asks once more as it was asked (#251).
  const send = async (text: string, again?: Attachment[], againAbout?: Chosen[], fresh?: StoredDocument[], asking?: number,
                      question?: UserTurn) => {
    // What goes with it, what it asks about, and the documents it is answered from (lib/ask.ts).
    const { attachments, asked, chosen, documentIds } = questionFor({ pending, again, againAbout, about, inCase: !!caseId, conversationDocs,
                                                                     documents: caseId ? fresh ?? documents : null });
    const docIds = new Set(documentIds);
    // asked again, it is the question already there: the new answer is one more version of its answers (board 81)
    const user: UserTurn = question ?? { id: nextId(), role: "user", text, attachments, ...(asked.length ? { about: asked } : {}) };
    setAboutGone(false);
    const reply: AssistantTurn = { id: nextId(), role: "assistant", text: "", citations: [], status: "streaming", grounded: docIds.size > 0,
                                   ...(thinking ? { thinking: true } : {}) };

    if (!again) setPending((p) => p.filter(staysInComposer));
    setConversation((c) => (question ? answeredAgain(c, question.id, reply) : asked_(c, user, reply)));
    setBusy(true);
    setProblem(null);
    abort.current = new AbortController();
    stopped.current = false;
    const update = (patch: Partial<AssistantTurn>) =>
      changeTurns((ts) => ts.map((t) => (t.id === reply.id ? ({ ...t, ...patch } as AssistantTurn) : t)));
    let streamed = "";
    let sources: Citation[] = [];
    let whole: boolean | null = null;  // the last status: were the documents read in full?
    // *Thorough*: the reasoning as it comes, and how long it took until the answer's first word.
    let thought = "";
    let thinkFrom: number | null = null;
    let thinkSeconds: number | undefined;
    const thoughtSoFar = () => (thought ? { reasoning: thought, ...(thinkSeconds !== undefined ? { thoughtSeconds: thinkSeconds } : {}) } : {});
    let retryWith: StoredDocument[] | null = null;
    let now: StoredDocument[] | null = null;
    let next: ReturnType<typeof afterDeletion> = null;
    // what a new question follows: the answer shown last that the server numbered (#251)
    const after = asking === undefined ? await answerFollowed(turns) : {};
    let numbered: { question: number; answer: number | null } | null = null;  // what the server said it stored
    const knownAnswers = new Set(conversation.turns.filter((t) => t.role === "assistant").map((t) => t.seq));  // the versions before this one
    const said: AnswerHandlers = {
      onDelta: (delta) => {
        streamed += delta;
        if (thinkFrom !== null && thinkSeconds === undefined) thinkSeconds = (Date.now() - thinkFrom) / 1000;
        update({ text: streamed, ...thoughtSoFar() });
      },
      onStatus: (step) => { if (step.complete !== null) whole = step.complete; update({ step }); },
      onSources: (c) => { sources = c; },
      onThinking: (piece) => {
        if (thinkFrom === null) thinkFrom = Date.now();
        thought += piece;
        update({ reasoning: thought });
      },
      // the numbers the server gave the question and, once stored, the answer: what follows, Regenerate and Save name
      onStored: (numbers) => {
        numbered = numbers;
        changeTurns((ts) => withStored(ts, user.id, reply.id, numbers));
      },
    };
    try {
      // The server keeps the conversation and stores each turn as it answers (suveryn-tracker#251): only the question
      // goes, with the answer it follows. With the store down, nothing is asked (``disabledReason``).
      const done = await askInConversation(conversationId, asking !== undefined ? { again: asking } : {
        text, document_ids: [...docIds], about: asked.map((c) => c.documentId),
        attached: attachments.filter((a) => a.documentId && isReady(a)).map((a) => a.documentId!),
        ...(caseId ? { case_id: caseId } : {}), ...(chosenModel ? { model: chosenModel } : {}), ...(thinking ? { thinking: true } : {}),
        ...after }, said, abort.current.signal);
      update(answerPatch(done, { thought, thinkSeconds, partial: asked.length > 0 && whole === false }));
    } catch (e) {
      const kind = failureKind(e, { stopped: stopped.current, streamed, inCase: !!caseId, retried: !!fresh, cutOffMessage: m.streamCutOff });
      if (kind === "stopped") {
        // Stopped (docs/design/chat-ui.md §5): what was written stays, with the passages its markers
        // point to, marked unchecked; the server has stopped the model.
        update({ text: streamed, citations: sources, status: "stopped", step: undefined, ...thoughtSoFar() });
      } else if (kind === "cutOff") {
        // The connection dropped mid-answer (§5, artboard 09): what arrived stays, unchecked, with
        // *Regenerate*; the server is checked at once, so the bar says whether it can be reached.
        update({ text: streamed, citations: sources, status: "error", cutOff: true, error: m.answerCutOff, step: undefined, ...thoughtSoFar() });
        checkNow();
      } else if (kind === "maybeDeleted" && (now = await documentsNow()) && (next = afterDeletion(docIds, chosen.size, now))) {
        // A colleague deleted one of the case's documents since this page read the list (lib/questionDocuments.ts).
        // asked again (Regenerate), it is the stored question with its documents: no retry as a new question
        if (next === "retry" && asking === undefined) retryWith = now;
        else update({ text: "", status: "error", error: m.messages["answer.document_not_found"], failure: { kind: "refused", code: "answer.document_not_found" } });
      } else {
        // Gateway contract: after an error, discard any partial answer.
        update({ text: "", status: "error", error: (e as Error).message,
                 ...(messageKept(e) ? { failure: messageKept(e) } : {}) });  // mid-stream, or refused before it started (#312)
        if (e instanceof TypeError) checkNow();
      }
    } finally {
      setBusy(false);
      abort.current = null;
      refresh("models", listModels(), setModels); // which model is loaded may have changed
    }
    refreshConversations();  // a new conversation is listed, a known one moves up
    // stopped (or cut off) before the server said the answer's number: it is stored as the connection closes, and
    // found by its question, so it counts among the question's versions (board 81)
    const stored = numbered as { question: number; answer: number | null } | null;
    const found = stored && stored.answer === null ? await answerStored(readConversation, stored.question, knownAnswers) : null;
    // shown or switched away from meanwhile: it is one of the turns known all the same
    if (found) changeTurns((ts) => withStored(ts, user.id, reply.id, { question: stored!.question, answer: found.answer }));
    // a document deleted while this answer was written: read again now that it is stored (and numbered), so it stays
    if (deletedHere.current.size > 0) readOpenAgain();
    if (retryWith) {  // a new question only (``asking`` undefined): the pair goes, asked once more with the documents now
      setConversation((c) => without(c, new Set([user.id, reply.id])));
      await send(text, attachments, asked, retryWith);
    }
  };

  // Regenerate (board 81): the question of the answer at ``i`` again, as it was asked; the answer is kept as a version,
  // and what followed it leaves the screen (one arrow away).
  const regenerable = (i: number) => !locked && canRegenerate(turns, i, { busy, disabled: !!disabledReason });
  const regenerate = (i: number) => {
    // another version of a stored question's answers, or a refused one asked anew (lib/versions.ts)
    const question = turns[i - 1] as UserTurn, again = regenerating(conversation, turns, i);
    setConversation((c) => regenerating(c, turns, i).conversation);  // from the latest turns known
    send(question.text, question.attachments, question.about ?? [], undefined, again.asking, again.question);
  };
  // An answer's versions (board 81): ‹ n / total ›; switching changes everything below it to that version's branch.
  const versionsAt = (i: number): AnswerVersions | null => {
    const v = versionsOf(conversation, turns, i);
    const to = (n: number, which: 0 | 1) => () => {
      setConversation((c) => switchedTo(c, v!.versions[n - 1]));
      setVersionSaid(m.answerVersion({ n, total: v!.total }));
      focusArrow.current = { of: turns[i - 1].id, which };
    };
    return v && { of: turns[i - 1].id, n: v.n, total: v.total, busy, onPrevious: to(v.n - 1, 0), onNext: to(v.n + 1, 1) };
  };

  // The start screen: no case, nothing asked yet. First use: no conversations and no cases yet.
  const start = view === "chat" && !currentCase && turns.length === 0;
  const firstUse = start && allConversations.length === 0 && cases.length === 0;
  const firstName = (me.name || me.username).split(/\s+/)[0];
  const viewTitle = view === "conversations" ? m.conversations : view === "cases" ? m.cases : view === "documents" ? m.documents
    : view === "search" ? m.search : view === "usage" ? m.myUsage : view === "admin" ? m.administration : "";

  // The left column (docs/design/chat-ui.md §2); on a narrow screen a drawer that closes once something is chosen.
  const closing = <A extends unknown[]>(f: (...a: A) => unknown) => (...a: A) => { setDrawer(false); f(...a); };
  const fullWidth = FULL_WIDTH.has(view);
  const railed = fullWidth ? columnHere !== view : collapsed;
  const onCollapse = (c: boolean) => (fullWidth ? setColumnHere(c ? null : view) : setCollapsed(c));
  const sidebar = (inDrawer: boolean) => (
      <Sidebar user={self} view={view} onClose={inDrawer ? () => setDrawer(false) : undefined} admin={(me.admin ?? false) && !adminGone} collapsed={inDrawer ? false : railed} onCollapse={onCollapse}
               conversations={allConversations} caseConversations={conversations} documents={allDocuments} cases={cases}
               currentCase={currentCase} currentConversation={openRunId ? current?.id ?? "" : conversationId}
               casesNote={health === null || casesReady ? null : worded({ ready: null, failed: m.casesFailed, unavailable: m.casesUnavailable
                 } satisfies Record<StoreStatus["status"], string | null>, health.cases?.status ?? "unavailable", m.casesUnknown)}
               historyNote={health === null || historyReady ? null : worded({ ready: null, failed: m.historyFailed, unavailable: m.historyUnavailable
                 } satisfies Record<StoreStatus["status"], string | null>, health.history?.status ?? "unavailable", m.historyUnknown)}
               documentsNote={health === null || documentsReady ? null :
                 worded({ ready: null, starting: m.documentsStarting, unavailable: m.documentsUnavailable, failed: m.documentsFailed
                        } satisfies Record<Health["documents"]["status"], string | null>, health.documents.status, m.documentsUnknown)}
               onNewConversation={closing((outside) => { if (outside && caseId) goTo(null); newChat(); })} onNewCase={closing(() => setNewCase(true))}
               onOpenView={closing((v: SideView) => { setOverviewFilter("all"); setView(v); })} onOpenConversation={closing(openListed)} onOpenDocument={closing(openDocument)} onOpenCase={closing(openCase)}
               onCaseAction={closing(caseAction)} onConversationAction={conversationAction}
               pinHint={pinHint} tokensToday={tokensToday} activePlaybooks={activePlaybooks} onOpenUsage={closing(() => setView("usage"))}
               onOpenAdmin={closing((page) => { setAdminPage(page); setView("admin"); })} onOpenSettings={closing(() => setShowSettings(true))}
               onOpenAvatar={closing(() => setShowAvatar(true))} onSignOut={closing(requestSignOut)} runState={runState} />
  );

  // The open case's one menu: in its header, or in the top bar on a narrow screen.
  const caseMenu = currentCase && (
            <ActionMenu className="case-menu" aria-label={m.caseMenu({ reference: currentCase!.reference })} menuLabel={m.caseMenu({ reference: currentCase!.reference })}
                        placement="bottom end"
                        header={<span className="ui-menu-eyebrow">{caseTypeLabel(currentCase!.type, caseTypes)}
                          {role && ` · ${roleLabel(role, m)}`}</span>}
                        entries={[
                          { id: "members", label: m.caseSettings, icon: <SlidersHorizontal size={16} />, meta: caseMembers.length ? String(caseMembers.length) : undefined },
                          ...(canShare ? [current?.shared
                            ? { id: "unshare", label: m.unshareConversation, icon: <UsersRound size={16} />, meta: m.sharedHint }
                            // §11: not in a strictly confidential case (disabled)
                            : { id: "share", label: m.shareConversation, icon: <Share2 size={16} />, isDisabled: !!currentCase!.confidential }] : []),
                          ...(manages || administers ? [{ id: "log", label: m.accessLog, icon: <ScrollText size={16} /> }] : []),
                          ...(manages && !closed ? ["-" as const,
                            { id: "close", label: m.closeCase, icon: <Lock size={16} /> },
                            { id: "delete", label: m.deleteCase, icon: <Trash size={16} />, tone: "accent" as const }] : []),
                        ]}
                        onAction={(id) => {
                          if (id === "members") openSettings();
                          else if (id === "share") share(true);
                          else if (id === "unshare") share(false);
                          else if (id === "log") setShowLog(true);
                          else if (id === "close") setClosingCase(true);
                          else if (id === "delete") setDeletingCase(true);
                        }}>
              <Ellipsis size={16} aria-hidden />
            </ActionMenu>
  );

  // Save to case (docs/design/chat-ui.md §5): a finished answer in a case, for a contributor, the case open.
  const setTurn = (id: string, patch: Partial<AssistantTurn>) =>
    changeTurns((ts) => ts.map((t) => (t.id === id ? ({ ...t, ...patch } as AssistantTurn) : t)));
  const saveControls = (t: AssistantTurn): SaveToCase | null => {
    const state = saveState(t, { inCase: !!caseId, contributes, closed, readOnly, savedHere, documents });
    if (!currentCase || !caseId || !state || t.seq === undefined) return null;  // only an answer the server stored
    return {
      caseRef: currentCase.reference, ...state,
      onSave: async () => {
        try {
          // the server copies the answer it stored, as it was written (#251)
          const r = await saveTurnAsDocument(conversationId, t.seq!);
          setTurn(t.id, { saved: { documentId: r.id, filename: r.filename } });
          setSavedHere((s) => new Set(s).add(t.id));
          refreshDocuments();
        } catch (e) { setProblem(said(e, m.saveToCaseFailed({ why: (e as Error).message }))); }
      },
      onOpen: () => showOverview("documents", currentCase.id),
      onUndo: async () => {
        if (!t.saved) return;
        try {
          await deleteDocument(t.saved.documentId, "clean", caseId);
          setTurn(t.id, { saved: undefined });
          setSavedHere((s) => { const n = new Set(s); n.delete(t.id); return n; });
          refreshDocuments();
        } catch (e) { setProblem(said(e, m.undoSaveFailed({ why: (e as Error).message }))); }
      },
    };
  };
  // A saved answer's Word file, built again from what was saved.
  const downloadSaved = async (d: AllDocument) => {
    try {
      const { content } = await documentContent(d.id, d.case_id);
      const { saveBlob } = await import("./lib/office");
      saveBlob(d.filename, await savedWord(content, m, lang(), watermark(caseById(d.case_id), me.name || me.username, m, locale())));
    } catch (e) { setProblem(said(e, m.downloadFailedWhy({ why: (e as Error).message }))); }
  };

  // Stop: the request is aborted, which closes the connection; the gateway then stops the model.
  const stop = () => {
    if (!abort.current) return;
    stopped.current = true;
    abort.current.abort();
  };
  // Esc stops an answer being written, wherever the focus is, unless a menu or dialog takes it first.
  useEffect(() => {
    if (!busy) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      if ((e.target as Element | null)?.closest?.("[role=dialog], [role=menu], [role=listbox], [role=alertdialog]")) return;
      stop();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [busy]);

  // The source panel: a citation opens its source there; the same one again closes it. It closes when
  // the conversation, the place or the view changes, and with Esc when no answer is being written
  // (while one is, Esc stops it; inside the panel Esc closes the panel: Messages.tsx).
  const openSource = (turnId: string) => (s: OpenSource) =>
    setSource((cur) => (cur?.turnId === turnId && cur.n === s.n && cur.occ === s.occ ? null : { ...s, turnId }));
  useEffect(() => setSource(null), [conversationId, caseId, view]);
  useEffect(() => {
    if (!source || busy) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      if ((e.target as Element | null)?.closest?.("[role=dialog], [role=menu], [role=listbox], [role=alertdialog]")) return;
      setSource(null);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [source, busy]);
  const sourceTurn = source ? turns.find((t): t is AssistantTurn => t.id === source.turnId && t.role === "assistant") : undefined;
  const sourcePanel = view === "chat" && source && sourceTurn && sourceTurn.citations[source.n - 1] && (
    <SourcePanel key={source.turnId} turn={sourceTurn} open={source} filenames={filenames} caseRef={currentCase?.reference ?? null}
                 present={present} caseId={caseId}
                 onSource={openSource(source.turnId)} onClose={() => setSource(null)} />
  );

  // The open run's playbook, its words, and the facts panel beside it (in the source panel's place).
  // the run's own playbook (the manifest it started under) before the installed one, which may be newer
  const runPlaybook = playbookOfRun(openRun);
  const nameOfUsername = (u: string) => memberName(caseMembers, u);
  const runChanged = (r: Run) => {
    setOpenRun(r);
    refreshConversations();
    if (r.status === "done") refreshDocuments();
  };
  const showRunPanel = (v: RunPanelView | null) => {
    if (v && !runPanel) runPanelOpener.current = document.activeElement as HTMLElement | null;
    if (!v) window.setTimeout(() => runPanelOpener.current?.focus(), 0);
    setRunPanel(v);
  };
  const runLive = runIsLive(openRun);
  // a fact's source opens the conversation's own source panel (board P02); the list is the playbook's own (P03)
  const factsPanel = view === "chat" && openRun && currentCase && runPanel && openRun.facts.length > 0 && (runPanel.kind === "source"
    ? <RunSourcePanel key={`${openRun.id}-${runPanel.fact}`} run={openRun} fact={runPanel.fact} fromList={runPanel.fromList}
                      caseRef={currentCase.reference} present={present} caseId={currentCase.id} onView={showRunPanel} onClose={() => showRunPanel(null)} />
    : <RunPanel key={openRun.id} run={openRun} words={playbookWords(runPlaybook, language)} view={runPanel} onView={showRunPanel}
                lists={runPlaybook?.lists ?? {}} steps={runPlaybook?.steps ?? []} kase={currentCase}
                canAnswer={contributes && !closed} onChanged={runChanged} onClose={() => showRunPanel(null)} />);

  const newChat = () => {
    setView("chat");
    setOpenRunId(null);
    abort.current?.abort();
    setConversation(NO_CONVERSATION);
    deletedHere.current.clear();
    setPending([]);
    setProblem(null);
    setConversationId(newConversationId());
    setAbout([]);
    setAboutGone(false);
    setThinking(thinkingDefault());  // a new conversation starts with the person's default (§5)
    setSavedHere(new Set());
  };

  // Going to a case or the personal space without starting a chat: the lists follow `caseId`. The
  // case as the server has it now (the role may have changed since the list was read); the server
  // notes the opening in the case's access log.
  const goTo = (c: Case | null) => {
    setCurrentCase(c);
    setOpenRunId(null);  // a run belongs to its case
    setDocuments([]);
    setJobs([]);
    setConversations([]);
    setCaseMembers([]);
    if (c && c.my_role !== null) refresh("case", getCase(c.id), (fresh) => setCurrentCase((cur) => (cur?.id === fresh.id ? fresh : cur)));
    if (c && c.my_role !== null) loadMembers(c.id);
  };
  // A case's members, unless another case was opened meanwhile, and the names of deleted accounts,
  // so what they did in the case keeps its name. Fetched when a case opens, never in the body: there
  // it ran on every render, and each answer caused the next (round 2, finding 1).
  const loadMembers = (id: string) => {
    refresh("members", listMembers(id), (ms) => { if (openCaseId.current === id) setCaseMembers(ms); });
    refresh("departed", departedNames(), setDeparted);
  };
  // Opening a case or the personal space: a new chat there.
  const openCase = (c: Case | null) => {
    if ((c?.id ?? null) === caseId) { setView("chat"); return; }
    goTo(c);
    newChat();
  };
  const caseById = (id: string | null | undefined) => (id ? cases.find((c) => c.id === id) ?? null : null);
  // A conversation from a list that spans every place: go to its place first (docs/design/chat-ui.md).
  const openListed = (c: ConversationSummary) => {
    if (inAnotherPlace(c.case_id, caseId)) goTo(caseById(c.case_id));
    else refreshConversations();  // the case's list may predate a colleague's sharing
    setView("chat");
    if (c.run_id) { openPlaybookRun(c.run_id); return; }  // a playbook run is a conversation the run shows
    openConversation(c.id);
  };
  // A run opens in the conversation's place; its facts panel opens by itself when it waits at the checkpoint.
  const openPlaybookRun = (runId: string) => {
    abort.current?.abort();
    setSource(null);
    setRunPanel(null);
    setOpenRunId(runId);
  };
  // The composer's Playbook menu: always a new conversation in the case, titled with the playbook (handover of
  // 30 October 2026, board 53). One live run per playbook per case: a second start opens the live one.
  const startPlaybook = async (slug: string, documentLanguage: DocumentLanguageChoice | null = null): Promise<boolean> => {
    if (!currentCase) return false;
    // a run of it still open in this case: choosing the playbook opens that conversation (board P04, 9)
    const open = lastRunOf(slug);
    if (open && open.case_id === currentCase.id && LIVE_RUN.includes(open.status)) { openPlaybookRun(open.id); return true; }
    try {
      const run = await startRun(currentCase.id, slug, lang(), documentLanguage);
      openPlaybookRun(run.id);
      setOpenRun(run);
      refreshConversations();
      return true;
    } catch (e) {
      const live = e instanceof HttpError ? liveRunInstead(e.problem) : null;
      if (live) openPlaybookRun(live); else setProblem(e);
      return !!live;  // nothing started: the menu keeps its language choice (#288)
    }
  };
  // A document from the list of everything: go to its place, with the document ready to ask about.
  const openDocument = (d: AllDocument) => {
    if (inAnotherPlace(d.case_id, caseId)) { goTo(caseById(d.case_id ?? null)); newChat(); }
    setView("chat");
    if (originKind(d) === "source") addDocument(d);  // never sūveryn's own output (cases.md decision 7)
  };
  const casesWithMembers: CaseOverview[] = overviewCases
    ?? cases.map((c) => ({ ...c, members: [], last_activity_at: null, last_activity_by: "" }));
  // who a live run waits for (board P04, 7; P01): the starter by name, from the case's members
  const starterName = (r: RunSummary) => (r.case_id === caseId ? names.get(r.starter ?? "") : undefined)
    ?? casesWithMembers.find((c) => c.id === r.case_id)?.members.find((x) => x.user === r.starter)?.name ?? r.started_by;
  const chipFor = (r: RunSummary) => runChipText(r, null, m.playbooks, m, language, { me: me.sub, starterName: starterName(r) });
  // the run's state beside it in the column, under its case (board P01): "wacht op u"
  const runState = (runId: string): string | null => {
    const r = openRun?.id === runId ? openRun : Object.values(activeRuns).find((x) => x.id === runId);
    if (!r) return null;
    return r.status === "waiting" ? waitsFor(r, runPlaybook, m, me.sub, starterName(r))
      : r.status === "reading" ? m.stepReading : r.status === "paused" ? m.runPaused : null;
  };
  // the playbook menu's line under each playbook (board P04, 9): its last run in this case
  const lastRunOf = (slug: string) => {
    const id = playbooks.find((p) => p.slug === slug)?.id;
    return id ? runsHere.find((r) => r.playbook_id === id && r.case_id === caseId) : undefined;
  };
  const playbookNotes = Object.fromEntries(playbooks.flatMap((p) => {
    const r = lastRunOf(p.slug);
    if (!r) return [];
    return [[p.slug, lastRunLine(r, p, m, me.sub, starterName(r))]];
  }));
  const pin = async (c: Case, pinned: boolean) => {
    try { await pinCase(c.id, pinned); refreshCases(); } catch (e) { setProblem(said(e, m.pinFailed({ why: (e as Error).message }))); }
  };
  const caseAction = (c: Case, action: CaseAction) => {
    if (action === "open") openCase(c);
    else if (action === "pin" || action === "unpin") pin(c, action === "pin");
    else if (needsCaseOpen(action)) {
      if (inAnotherPlace(c.id, caseId)) goTo(c);
      if (action === "members") openSettings();
      else if (action === "log") setShowLog(true);
      else setClosingCase(true);
    }
  };
  const share = async (shared: boolean) => {
    try { await shareConversation(conversationId, shared); refreshConversations(); } catch (e) { setProblem(said(e, m.shareFailed({ why: (e as Error).message }))); }
  };
  const removeCase = async () => {
    if (!currentCase) return;
    await deleteCase(currentCase.id);
    setDeletingCase(false);
    openCase(null);
    refreshCases();
  };
  // The case after closing, reopening or a change of its keep: shown at once, and the lists follow.
  const caseChanged = (c: Case) => {
    setCurrentCase(c);
    setCases((cs) => cs.map((x) => (x.id === c.id ? c : x)));
    refreshCases();
  };
  const shutCase = async () => {
    if (!currentCase) return;
    caseChanged(await closeCase(currentCase.id));
    setClosingCase(false);
  };

  const openConversation = async (id: string) => {
    setOpenRunId(null);
    if (id === conversationId) { setView("chat"); return; }
    try {
      const c = await getConversation(id);
      abort.current?.abort();
      // the branch shown, with its Ask about choice (§10) and Fast or Thorough (§5); the documents named as they are now
      const opened = reopened(c.turns, thinkingDefault(), id, documentName);
      setConversationId(id);
      setSavedHere(new Set());
      setConversation(opened.conversation);
      deletedHere.current.clear();
      setAbout(opened.about);
      setThinking(opened.thinking);
      setAboutGone(false);
      setPending([]);
      setProblem(null);
    } catch (e) {
      setProblem(said(e, m.openFailed({ why: (e as Error).message })));
      refreshConversations();
    }
  };

  // The conversation menu (docs/design/chat-ui.md §3 and §4), in the column and the Conversations overview.
  const pinOwnConversation = async (c: ConversationSummary, pinned: boolean) => {
    try {
      await pinConversation(c.id, pinned);
      // A sixth pinned conversation works, and says once that a case keeps them together (§3).
      if (pinHintDue(allConversations, c.id, pinned, pinHintShown())) {
        setPinHint(true);
        rememberPinHint();
      }
      refreshConversations();
    } catch (e) {
      setProblem(said(e, m.pinConversationFailed({ why: (e as Error).message })));
    }
  };
  const conversationAction = (c: ConversationSummary, action: ConversationAction) => {
    if (action === "pin" || action === "unpin") pinOwnConversation(c, action === "pin");
    else if (action === "rename") setRenaming(c);
    else if (action === "move") setMoving(c);
    else if (action === "delete") removeConversation(c.id);
  };
  // Moved: the open conversation follows it into the case, which reads the case's documents from now on.
  const conversationMoved = (c: ConversationSummary) => {
    setMoving(null);
    if (c.id === conversationId) {
      setPending([]);
      goTo(caseById(c.case_id));
      setView("chat");
    }
    refreshConversations();
  };

  const removeConversation = async (id: string) => {
    try {
      await deleteConversation(id);
      if (id === conversationId) newChat();
      refreshConversations();
    } catch (e) {
      setProblem(said(e, m.deleteConversationFailed({ why: (e as Error).message })));
    }
  };

  // Signing out with saved conversations asks first: keep them (the default) or delete them.
  const requestSignOut = () => (asksBeforeSignOut(historyReady, conversations.length) ? setAskingSignOut(true) : signOut());
  const deleteHistoryAndSignOut = async () => {
    abort.current?.abort();
    await deleteAllConversations();
    await signOut();
  };

  // Deleting a document (suveryn-tracker#12): if saved conversations cite it, ask whether they go too.
  const [deleting, setDeleting] = useState<{ doc: StoredDocument; conversations: string[]; where: string | null } | null>(null);
  const remove = async (d: StoredDocument, where: string | null = caseId) => {
    let using: string[] = [];
    // Whether the saved conversations that cite it can be asked about (lib/documentActions.ts).
    const check = citingCheck(historyReady, health?.history?.status);
    if (check === "refuse") {
      setProblem(m.deleteDocumentFailed({ file: d.filename, why: m.conversationsUnreachable }));
      return;
    }
    if (check === "ask") {
      // Not known which conversations cite it: nothing is deleted, rather than skip the question
      // whether they go too (Pod check of f0ff96c, the database stopped).
      try { using = (await documentConversations(d.id, where)).map((c) => c.id); } catch (e) {
        const { why, unreachable } = deleteRefusal(e, m);
        setProblem(m.deleteDocumentFailed({ file: d.filename, why }));
        if (unreachable) checkNow();
        return;
      }
    }
    if (using.length > 0) setDeleting({ doc: d, conversations: using, where });
    else await deleteNow(d, "clean", [], where).catch((e: unknown) => setProblem(said(e, m.deleteDocumentFailed({ file: d.filename, why: failureText(e) }))));
  };
  // A document deleted from the list of everything (docs/design/chat-ui.md): asked in its own place.
  const removeListed = (d: AllDocument) => {
    const target = d.case_id ?? null;
    if (inAnotherPlace(target, caseId)) { goTo(caseById(target)); newChat(); }
    setView("chat");
    remove(d, target);
  };
  // The open conversation read again from the server, which took the documents deleted here out of every turn: still
  // on the branch shown. Not readable now: never shown with their passages, and said why.
  const deletedHere = useRef(new Set<string>());
  const readOpenAgain = () => {
    const id = conversationId, gone = new Set(deletedHere.current);
    deletedHere.current.clear();
    getConversation(id).then((c) => {
      const read = savedConversation(c.turns, id, (doc) => (gone.has(doc) ? undefined : documentName(doc)));
      setConversation((was) => (id === conversationIdNow.current ? readAgain(was, read) : was));
    }).catch((e) => {
      if (id !== conversationIdNow.current) return;
      newChat();
      setProblem(said(e, m.openFailed({ why: (e as Error).message })));
    });
  };
  const deleteNow = async (d: StoredDocument, conversations: "clean" | "delete", using: string[], where: string | null = caseId) => {
    await deleteDocument(d.id, conversations, where);
    setPending((p) => p.filter((a) => a.documentId !== d.id));
    // every version known, not only the one shown: the server cleaned them all, so the conversation is read again as
    // it now is, the document's passages and name gone (one clean-up, the server's: #251)
    const open = afterDelete({ documentId: d.id, turns: conversation.turns, conversationId, conversations, deleted: using });
    if (open === "new") newChat();
    else if (open === "clean") {
      deletedHere.current.add(d.id);
      // an answer being written: read again once it is (review of step 4a), or it would be lost from the screen
      if (!abort.current) readOpenAgain();
    }
    setDeleting(null);
    refreshDocuments();
    refreshConversations();
  };

  // ---------------------------------------------------------------- view
  return (
    <div className="app" data-sidebar={railed ? "collapsed" : undefined} data-panel={(sourcePanel || factsPanel) && !narrow ? true : undefined}>
{narrow
        ? <Drawer isOpen={drawer} onClose={() => setDrawer(false)} label={m.navigation}>{sidebar(true)}</Drawer>
        : sidebar(false)}
      <SettingsDialog open={showSettings} me={self} thinks={models.some((x) => x.thinks)} onClose={() => setShowSettings(false)}
                      onPicture={() => { setShowSettings(false); setShowAvatar(true); }} />
      <NewCaseDialog open={newCase} officeWide={!!me.office_wide} cases={cases} onCancel={() => setNewCase(false)}
                     onOpenExisting={(c) => { setNewCase(false); openCase(c); }}
                     onCreated={(c) => { setNewCase(false); setCases((cs) => [c, ...cs]); openCase(c); }} />
      <RenameConversationDialog conversation={renaming} onCancel={() => setRenaming(null)}
                                onDone={() => { setRenaming(null); refreshConversations(); }} />
      <MoveConversationDialog conversation={moving} cases={cases} onCancel={() => setMoving(null)} onDone={conversationMoved} />
      <DeleteCaseDialog open={deletingCase} kase={currentCase} onDelete={removeCase} onCancel={() => setDeletingCase(false)} />
      <CloseCaseDialog open={closingCase} kase={currentCase} period={me.cases_keep} onCloseCase={shutCase} onCancel={() => setClosingCase(false)} />
      <AvatarDialog open={showAvatar} me={self} onClose={() => setShowAvatar(false)} onChanged={setAvatar} />
      {currentCase && (
        <MembersDialog open={showMembers} kase={currentCase} canManage={manages && !closed} canHandOver={manages || administers} focus={settingsAt}
                       officeWide={me.office_wide ?? false} onClose={() => { setShowMembers(false); loadMembers(currentCase.id); }}
                       sharedCount={conversations.filter((x) => x.shared).length}
                       onChanged={(c) => { setCurrentCase(c); setCases((cs) => cs.map((x) => (x.id === c.id ? c : x))); refreshConversations(); }} />
      )}
      {currentCase && <AccessLogDialog open={showLog} kase={currentCase} onClose={() => setShowLog(false)} />}
      <DeleteDocumentDialog open={deleting !== null} filename={deleting?.doc.filename ?? ""}
                            conversations={deleting?.conversations.length ?? 0}
                            onDelete={(what) => deleteNow(deleting!.doc, what, deleting!.conversations, deleting!.where)}
                            onCancel={() => setDeleting(null)} />
      <SignOutDialog open={askingSignOut} onKeep={signOut} onDelete={deleteHistoryAndSignOut}
                     onCancel={() => setAskingSignOut(false)} />

      <WatermarkContext.Provider value={markNow}>
      <main className="main" data-start={start || undefined} data-case={view === "chat" && currentCase ? true : undefined}>
        {narrow && (
          // Narrow screens (§2, artboard 15): a 56px bar with the menu button and where you are.
          <header className="top-bar">
            <IconButton label={m.openMenu} onPress={() => setDrawer(true)}><Menu size={20} aria-hidden /></IconButton>
            <span className="top-bar-where">
              {currentCase && <span className="top-bar-case">{closed ? <Lock size={12} aria-hidden /> : <Folder size={12} aria-hidden />} <b>{currentCase.reference}</b> {currentCase.name}</span>}
              <span className="top-bar-title">{view === "chat" ? (openRunId && openRun
                ? (playbookWords(runPlaybook, language).title || current?.title || "")
                  + (runLive && runStatusWord(openRun, runPlaybook, m) ? ` · ${runStatusWord(openRun, runPlaybook, m)}` : "")
                : current?.title ?? (turns.length ? conversationTitle(turns) : m.newConversation)) : viewTitle}</span>
            </span>
            {/* on a phone too: the run's state above, and every fact a tap away (VM regression e0f2e26, finding 9) */}
            {view === "chat" && openRun && runLive && openRun.facts.length > 0 && (
              <IconButton label={`${m.factsPanel} · ${factsCountText(m, { ...openRun, playbook: runPlaybook })}`} aria-pressed={runPanel?.kind === "list"}
                          onPress={() => showRunPanel(runPanel?.kind === "list" ? null : { kind: "list" })}>
                <FileText size={18} aria-hidden />
              </IconButton>
            )}
            {view === "chat" && caseMenu}
          </header>
        )}
        {!reachable && <OfflineBar nextCheck={nextCheck} onTryNow={checkNow} />}
        {reachable && view === "chat" && backupReason && !backupBarDismissed && (
          <BackupBar reason={backupReason} onDismiss={() => setBackupBarDismissed(true)}
                     onOpen={() => { backupsReadAt.current = 0; setAdminPage("backups"); setView("admin"); }} />
        )}
        {problem != null && <FailureBanner failure={problem} />}
        {view === "usage" && <div className="conversation"><UsageView onBack={() => setView("chat")} /></div>}
        {view === "admin" && <AdminView me={me.sub ?? ""} consoleUrl={me.admin_console_url} onBack={() => setView("chat")} initialPage={adminPage}
                                         onLostAdministration={() => { setAdminGone(true); setView("chat"); }} />}
        {view === "conversations" && <div className="conversation conversation-wide">
          <ConversationsOverview key={overviewFilter} initialCase={overviewFilter} conversations={allConversations} cases={casesWithMembers} me={me}
                                 onOpen={openListed} onAction={conversationAction} onNew={newChat} />
        </div>}
        {view === "documents" && <div className="conversation conversation-wide">
          <DocumentsOverview key={overviewFilter} initialCase={overviewFilter} onDownload={downloadSaved} me={me} departed={departed}
                             documents={allDocuments} jobs={jobs} jobsCase={caseId} cases={casesWithMembers} onOpen={openDocument} onDelete={removeListed}
                             onUpload={(files) => { setView("chat"); if (documentsReady) attachFiles(files); else setProblem(m.documentsCantBeAdded); }}
                             onUseAsSource={async (d) => {
                               try { await confirmAsSource(d.id, d.case_id); refresh("allDocuments", listAllDocuments(), setAllDocuments); refreshDocuments(); }
                               catch (e) { setProblem(said(e, m.useAsSourceFailed({ why: (e as Error).message }))); }
                             }} />
        </div>}
        {view === "cases" && <div className="conversation conversation-wide">
          <CasesOverview cases={casesWithMembers} documents={allDocuments} conversations={allConversations} activeRuns={activeRuns}
                         runChip={chipFor} onOpen={openCase} onPin={pin} onNew={() => setNewCase(true)} onAction={caseAction}
                         onShowDocuments={(id) => showOverview("documents", id)} onShowConversations={(id) => showOverview("conversations", id)} />
        </div>}
        {view === "search" && <div className="conversation">
          <SearchView conversations={allConversations} documents={allDocuments} cases={cases} current={caseId}
                      onOpenConversation={openListed} onOpenDocument={openDocument} onOpenCase={openCase} onBack={() => setView("chat")} />
        </div>}
        {view === "chat" && <>
        {!currentCase && !narrow && current && !current.case_id && (
          // Board G03: a personal conversation's title bar; the chevron opens the same menu as its row in the
          // column (G05: pin, rename, move to a case, delete). A conversation in a case has the case header.
          <header className="case-head conversation-head">
            <span className="case-title" title={current.title ?? undefined}>{listedTitle(current)}</span>
            <ActionMenu className="conversation-head-menu" aria-label={m.conversationMenu({ title: listedTitle(current) })} menuLabel={m.conversationMenu({ title: listedTitle(current) })}
                        entries={conversationMenu(current, me.sub, m)} placement="bottom start"
                        onAction={(a) => conversationAction(current, a as ConversationAction)}>
              <ChevronDown size={16} aria-hidden />
            </ActionMenu>
          </header>
        )}
        {currentCase?.confidential && <ConfidentialBand narrow={narrow} onChangeAccess={manages && !closed ? () => openSettings("access") : null}
                                                        manager={(() => { const x = caseMembers.find((y) => y.role === "manager"); return x ? x.name || x.username : ""; })()} />}
        {currentCase && (
          // The case header (docs/design/chat-ui.md §5, artboard 02): the case and its type, the
          // conversation, the members (the manager set apart), its documents and one menu for the case's actions.
          <header className="case-head">
            {closed ? <Lock size={15} aria-hidden /> : currentCase.confidential ? <FolderKey size={15} aria-hidden /> : <Folder size={15} aria-hidden />}
            <span className="case-ref">{currentCase.reference}</span>
            <span className="case-name" title={currentCase.name}>{currentCase.name}</span>
            <span className="case-type">{caseTypeLabel(currentCase.type, caseTypes)}</span>
            {openRunId && openRun ? <>
              <span className="case-sep" aria-hidden>/</span>
              {/* a playbook's conversation: its title and, while it runs, its state: the one place the state is said */}
              <span className="case-title">{playbookWords(runPlaybook, language).title || current?.title}
                {runLive && runStatusWord(openRun, runPlaybook, m) ? ` · ${runStatusWord(openRun, runPlaybook, m)}` : ""}</span>
            </> : !openRunId && (current || turns.length > 0) && <>
              <span className="case-sep" aria-hidden>/</span>
              <span className="case-title">{current?.title ?? conversationTitle(turns)}</span>
            </>}
            <span className="case-space" />
            {caseMembers.length > 0 && (
              <Button variant="plain" className="case-members" onPress={() => openSettings()}
                      aria-label={m.headMembers({ names: caseMembers.map((x) => (x.role === "manager" ? m.asManager({ name: x.name || x.username }) : x.name || x.username)).join(", ") })}>
                <CaseFaces members={caseMembers} />
              </Button>
            )}
            {openRun && runLive && openRun.facts.length > 0 && (
              // every fact, beside the conversation (handover of 31 October 2026, 2.4); the count is here and nowhere else
              <Button variant="plain" className="case-documents case-facts" aria-pressed={runPanel?.kind === "list"} aria-controls="run-panel"
                      onPress={() => showRunPanel(runPanel?.kind === "list" ? null : { kind: "list" })}>
                <FileText size={14} aria-hidden /> {m.factsPanel} · <span aria-live="polite">{factsCountText(m, { ...openRun, playbook: runPlaybook })}</span>
              </Button>
            )}
            {!administers && (
              <Button variant="plain" className="case-documents" onPress={() => showOverview("documents", currentCase.id)}
                      aria-label={m.documentsOfCase({ ref: currentCase.reference, n: documents.length })}>
                <FileText size={14} aria-hidden /> {m.documentCount({ n: documents.length })}
              </Button>
            )}
            {caseMenu}
          </header>
        )}
        {currentCase && closed && (
          <CaseState kase={currentCase} canReopen={manages} canKeep={manages || administers} onChanged={caseChanged} />
        )}
        {administers ? (
          <div className="conversation">
            <div className="empty">
              <h1>{currentCase!.name}</h1>
              <p>{m.adminCaseIntro}</p>
            </div>
          </div>
        ) : openRunId && currentCase ? (
          openRun ? (
            <RunThread run={openRun} kase={currentCase} playbook={runPlaybook} words={playbookWords(runPlaybook, language)} me={me.sub ?? undefined}
                       canAnswer={contributes && !closed} nameOf={nameOfUsername} documentOf={documentOf} panel={runPanel}
                       onChanged={runChanged} onPanel={showRunPanel} onDocumentsChanged={refreshDocuments}
                       onRestart={runPlaybook ? () => void startPlaybook(runPlaybook.slug) : undefined} />
          ) : (
            <div className="conversation">{runError != null && <FailureNotice failure={runError} />}</div>
          )
        ) : <>
        <div className="conversation">
          {start ? (
            // The start screen (§2, artboards 01 and 12): a welcome over the question box; on first use the
            // two ways in.
            <div className="start" data-first={firstUse || undefined}>
              <div className="start-head"><img src={icon} width={36} height={36} alt="" /><h1>{m.welcome({ name: firstName })}</h1></div>
              {firstUse && <>
                <div className="start-cards">
                  <section className="start-card"><MessageSquare size={18} aria-hidden /><h2>{m.askCardTitle}</h2><p>{m.askCardText}</p></section>
                  <section className="start-card"><Folder size={18} aria-hidden /><h2>{m.caseCardTitle}</h2><p>{m.caseCardText}</p>
                    {casesReady && <Button variant="secondary" size="small" onPress={() => setNewCase(true)}><FolderPlus size={14} aria-hidden /> {m.newCase}</Button>}
                  </section>
                </div>
              </>}
            </div>
          ) : turns.length === 0 ? (
            <div className="empty">
              <h1>{currentCase ? currentCase.name : TAGLINE}</h1>
              {/* in a case the question box says both things already: what to ask about, and where answers come from (#311) */}
              {!closed && !currentCase && <p>{m.emptyIntro}</p>}
            </div>
          ) : (
            turns.map((t, i) => (t.role === "user" ? <UserMessage key={t.id} turn={t} documentOf={documentOf} /> :
              // keyed by its question, so switching a version keeps the focus on the arrow pressed (board 81)
              <AssistantMessage key={turns[i - 1]?.role === "user" ? `answer-to-${turns[i - 1].id}` : t.id} turn={t} filenames={filenames}
                                caseRef={currentCase?.reference ?? null}
                                source={source?.turnId === t.id ? source : null} onSource={openSource(t.id)}
                                onRegenerate={regenerable(i) ? () => regenerate(i) : null} versions={versionsAt(i)}
                                question={turns[i - 1]?.role === "user" ? turns[i - 1].text : ""}
                                askedAbout={(() => { const q = turns[i - 1]; return q?.role === "user" && q.about?.length ? q.about.map((c) => c.documentId) : null; })()}
                                save={saveControls(t)} />))
          )}
          <p className="visually-hidden" aria-live="polite">{versionSaid}</p>
          <div ref={endRef} />
        </div>
        {/* board G19, state 6: a reader has no composer, only a note in its place */}
        {readerHere
          ? <div className="composer-wrap"><p className="composer-reader-note" role="status"><Eye size={14} aria-hidden /> {m.readerCantAsk}</p></div>
          : <Composer attachments={pending} models={models} chosenModel={chosenModel} onChooseModel={setChosenModel} busy={busy}
                  thinking={thinking} onThinking={setThinking}
                  disabledReason={disabledReason}
                  locked={locked}
                  askAbout={currentCase && !locked ? {
                    items: choosable(documents).map((d) => ({ id: d.id, label: d.filename,
                                                              meta: pickMeta(d, names.get(d.uploaded_by ?? "") ?? "", locale()) })),
                    selected: about.map((x) => x.documentId), names: about.map((x) => x.filename),
                    onChange: (ids) => { setAboutGone(false); setAbout(ids.map((id) => {
                      const d = documents.find((x) => x.id === id)!;
                      return { documentId: id, filename: d.filename };
                    })); },
                  } : null}
                  caseNote={aboutGone ? m.chosenGone : null /* what was chosen is on the Ask about chip, once (#311) */}
                  onAttach={(files) => (documentsReady ? attachFiles(files) :
                    setProblem(m.documentsCantBeAdded))}
                  onRemoveAttachment={removeAttachment}
                  onUseAsSource={useNoticedAsSource} onDeleteAttachment={deleteNoticed}
                  onSend={send} onStop={stop} caseReference={currentCase?.reference ?? null}
                  caseType={currentCase ? caseTypeLabel(currentCase.type, caseTypes) : null}
                  playbooks={playbooksFor === `${caseId} ${caseType}` ? playbooks : null} onPlaybook={administers ? undefined : (slug, docLang) => startPlaybook(slug, docLang)}
                  caseDocumentLanguage={currentCase?.document_language ?? null}
                  onChangeType={manages && !closed ? () => openSettings("type") : null} playbookNotes={playbookNotes}
                  compact={narrow} hint={start && firstUse ? m.personalHint : null} placeholder={start ? m.startPlaceholder : !currentCase && turns.length > 0 ? m.replyPlaceholder : undefined /* a personal conversation under way: "Reply…" (board G03) */}
                  workInCase={start && !firstUse && !narrow && casesReady ? { cases: cases.filter((c) => c.state === "open" && c.my_role !== null),
                                                                  onChoose: openCase, onNew: () => setNewCase(true) } : null} />}
        </>}
        </>}
      </main>
      </WatermarkContext.Provider>
      {sourcePanel && (narrow
        ? <Drawer isOpen side="right" onClose={() => setSource(null)} label={m.source({ n: source!.n })}>{sourcePanel}</Drawer>
        : sourcePanel)}
      {factsPanel && (narrow
        ? <Drawer isOpen side="right" onClose={() => showRunPanel(null)} label={m.factsPanel}>{factsPanel}</Drawer>
        : factsPanel)}
    </div>
  );
}
