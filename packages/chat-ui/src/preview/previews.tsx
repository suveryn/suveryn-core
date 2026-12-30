/**
 * Every preview: a real screen or dialog from src/components, given sample data, in one state.
 * `board` is the design board it answers to (canvas "Sūveryn · interface, stand van 6 nov"), so the
 * two can be put side by side. A new screen state gets its preview here in the same change.
 */
import { useEffect, type ReactNode } from "react";
import App from "../App";
import { AdminView } from "../components/Admin";
import { CloseCaseDialog, DeleteCaseDialog } from "../components/CaseDialogs";
import { AccessLogDialog, MembersDialog } from "../components/CaseMembers";
import { RenameConversationDialog } from "../components/ConversationDialogs";
import { UserMessage } from "../components/Messages";
import { SignOutDialog } from "../components/SignOutDialog";
import { HttpError } from "../api";
import { CASE_118, CASE_124, CONVERSATION, MANAGES_109, MANAGES_118 } from "./sample";
import { Steps, type Step } from "./steps";
import { hold, offline, replace } from "./fakeApi";
import { AS_READER_123, CASE_TAKEN, CONVERSATIONS_DOWN, SHARED_TO_CHECK, TO_CHECK, UNREADABLE, USAGE_DOWN, VERSIONS, VERSIONS_STOPPED_FAILED } from "./sample";
import { AS_READER, CACHE_OFF, EMPTY_OFFICE, KEY_TEST_DUE, NO_REFERENCES, NO_RUN, PASSWORD_RESET, RUN_DONE, RUN_CANCELLED, RUN_FAILED, RUN_PAUSED, RUN_READING, RUN_STOPPED, RUN_SUGGESTING } from "./sample";
import type { Lang } from "../i18n";

type Preview = {
  id: string; board: string; title: string; render: () => ReactNode;
  /** The board's language (the dialog boards are English, the rest Dutch); ?lang= overrides it. */
  lang?: Lang;
  /** The width the board draws it at, when not the desktop's (a phone: 390). */
  width?: number;
  /** Changes to the sample office before the screen starts (fakeApi.ts). */
  setup?: () => void;
};

const nothing = () => {};
const never = () => new Promise<void>(() => {});
// as the transport says them: with their message (a 504 is a part that is down, the status's general code)
const fails = () => Promise.reject(new HttpError("The server didn't answer in time.", 504, { kind: "unavailable", code: "system.unavailable", params: {} }));
const refuses = () => Promise.reject(new HttpError("Only the case's manager or an administrator can do this.", 403,
                                                   { kind: "refused", code: "case.manager_or_administrator_only", params: {} }));

/** Presses the dialog's main action once it is open: the busy and failed states are reached the
 *  way a person reaches them. */
function PressMain({ children }: { children: ReactNode }) {
  useEffect(() => {
    const t = setTimeout(() => document.querySelector<HTMLElement>('[data-dialog-role="primary"]')?.click(), 50);
    return () => clearTimeout(t);
  }, []);
  return <>{children}</>;
}

/** A personal conversation, opened from the Gesprekken overview (Recent shows only the newest eight). */
const HUURKOOP: Step[] = [{ click: "Gesprekken" }, { click: "Wat is een huurkoopformule?" }];

/** The whole app, signed in as Mieke Delarivière, brought into a state by `steps`. */
const app = (...steps: Step[]) => () => <Steps steps={steps}><App /></Steps>;

/** Administration on one of its pages, reached as an administrator does: the account menu, Beheer, the page. */
const admin = (page: string, ...steps: Step[]) =>
  app({ click: "Account: Test Beheerder" }, { click: "Beheer" }, ...(page === "Status" ? [] : [{ click: page, within: "Beheer" }]), ...steps);

export const PREVIEWS: Preview[] = [
  // G: the conversation (Dutch, as the boards)
  { id: "g01-start", board: "G01", lang: "nl", title: "Start, persoonlijk", render: app() },
  { id: "g02-case-conversation", board: "G02", lang: "nl", title: "Gesprek in een dossier",
    render: app({ click: "Akte van verkoop: nazicht clausules" }) },
  { id: "g03-collapsed", board: "G03", lang: "nl", title: "Ingeklapte kolom, persoonlijk gesprek",
    render: app(...HUURKOOP, { click: "Zijbalk inklappen" }) },
  { id: "g04-account-menu", board: "G04", lang: "nl", title: "Accountmenu",
    render: app({ click: "Account: Test Beheerder" }) },
  { id: "g05-new-menu", board: "G05", lang: "nl", title: "Menu Nieuw",
    render: app({ click: "Nieuw" }) },
  { id: "g06-conversations", board: "G06", lang: "nl", title: "Gesprekken, overzicht", render: app({ click: "Gesprekken" }) },
  { id: "g07-cases", board: "G07", lang: "nl", title: "Dossiers, overzicht", render: app({ click: "Dossiers" }) },
  { id: "g08-documents", board: "G08", lang: "nl", title: "Documenten, overzicht", render: app({ click: "Documenten" }) },
  { id: "g09-offline", board: "G09", lang: "nl", title: "Server niet bereikbaar, met een gesprek open",
    // the page loads, then the server goes away: the next health check (every 10 seconds) shows the bar
    setup: () => offline("/health", 3000), render: app(...HUURKOOP, { wait: 11_000 }) },
  { id: "g09-conversations-down", board: "G09", lang: "nl", title: "Gesprekken niet bewaard: er wordt niets gevraagd tot ze terug zijn",
    setup: () => replace(CONVERSATIONS_DOWN), render: app() },
  { id: "g10-busy", board: "G10", lang: "nl", title: "Bezig met een antwoord", setup: () => hold(/^\/v1\/conversations\/[^/]+\/questions$/),
    render: app({ type: "Wat is een huurkoopformule, in grote lijnen?", into: "Stel een vraag" }, { key: "Enter" }) },
  { id: "g11-source", board: "G11", lang: "nl", title: "Bronpaneel open",
    render: app({ click: "Akte van verkoop: nazicht clausules" }, { click: "Bron 1: Compromis_Hoeveweg.pdf, pagina 7" }) },
  { id: "g12-first-use", board: "G12", lang: "nl", title: "Eerste gebruik", setup: () => replace(EMPTY_OFFICE), render: app() },
  { id: "g13-upload", board: "G13", lang: "nl", title: "Documenten toevoegen: elke toestand van een kaart",
    render: app({ click: "124" }, { drop: ["Compromis_DeSmet.pdf", "Eigendomstitel_1998.pdf", "Bodemattest_scan.pdf", "Volmacht_koper.pdf", "Termijnen_aangepast.docx"] }) },
  { id: "g14-new-case", board: "G14", lang: "nl", title: "Nieuw dossier",
    render: app({ click: "Nieuw" }, { click: "Nieuw dossier" }) },
  // the code's own sentence, and the case as an action of its own (suveryn-tracker#156)
  { id: "g14-new-case-taken", board: "G14", lang: "nl", title: "Nieuw dossier: het nummer bestaat al",
    setup: () => replace(CASE_TAKEN),
    render: app({ click: "Nieuw" }, { click: "Nieuw dossier" }, { type: "123", into: "Referentie" }, { type: "Verkoop Kerkstraat", into: "Naam" },
                { click: "Dossier openen" }) },
  { id: "g16-table-saved", board: "G16", lang: "nl", title: "Een antwoord met een tabel, bewaard in het dossier",
    render: app({ click: "Betalingen en termijnen" }, { click: "Opslaan in dossier" }) },
  { id: "g16-save-answer", board: "G16", lang: "nl", title: "Antwoord bewaren: Word of Markdown",
    render: app({ click: "Akte van verkoop: nazicht clausules" }, { click: "Andere formaten" }) },
  { id: "g17-ask-about", board: "G17", lang: "nl", title: "Vraag over: documenten kiezen",
    render: app({ click: "123" }, { click: "Vraag over, alle documenten" }) },
  { id: "g18-ask-about-conversation", board: "G18", lang: "nl", title: "Vraag over: antwoord op één gekozen document",
    render: app({ click: "Prijs en kosten" }) },
  { id: "g19-mixed", board: "G19", lang: "nl", title: "4 · Niets gekozen, het antwoord uit drie documenten",
    render: app({ click: "Erfdienstbaarheden" }) },
  { id: "g19-reader", board: "G19", lang: "nl", title: "6 · Een lezer: geen composer", setup: () => replace(AS_READER_123),
    render: app({ click: "Prijs en kosten" }) },
  { id: "g19-narrow-sheet", board: "G19", lang: "nl", title: "7 · Smal (390 px): Vraag over als blad", width: 390,
    render: app({ click: "Menu openen" }, { click: "Prijs en kosten" }, { click: "Vraag over" }) },
  // An answer's versions (board 81, suveryn-tracker#251): ‹ n / total › first in its actions, Regenerate on every answer
  { id: "81-versions", board: "81", lang: "nl", title: "Twee versies van een antwoord, de tweede met een vervolgvraag",
    setup: () => replace(VERSIONS), render: app({ click: "Erfdienstbaarheden" }) },
  { id: "81-switched", board: "81", lang: "nl", title: "Teruggeschakeld naar versie 1: zonder vervolg",
    setup: () => replace(VERSIONS), render: app({ click: "Erfdienstbaarheden" }, { click: "Vorig antwoord" }) },
  { id: "81-regenerating", board: "81", lang: "nl", title: "Opnieuw genereren: versie 3 van 3 wordt geschreven",
    setup: () => { replace(VERSIONS); hold(/^\/v1\/conversations\/[^/]+\/questions$/); },
    render: app({ click: "Erfdienstbaarheden" }, { click: "Opnieuw genereren" }) },
  { id: "81-failed", board: "81", lang: "nl", title: "Een mislukte versie: alleen Opnieuw genereren",
    setup: () => replace(VERSIONS_STOPPED_FAILED), render: app({ click: "Erfdienstbaarheden" }) },
  { id: "81-stopped", board: "81", lang: "nl", title: "Een gestopte versie: Kopiëren en Opnieuw genereren",
    setup: () => replace(VERSIONS_STOPPED_FAILED), render: app({ click: "Erfdienstbaarheden" }, { click: "Vorig antwoord" }) },
  // A turn this version can't read, kept in its place (the founder's "Grey line", suveryn-tracker#159; no board yet)
  { id: "g02-unreadable", board: "G02", lang: "nl", title: "Een bericht dat deze versie niet kan tonen, op zijn plaats",
    setup: () => replace(UNREADABLE), render: app({ click: "Erfdienstbaarheden" }) },
  // board 85, tile 1: a sent question whose files need a check, with each reason the question box gives (what the reading
  // noticed, else which pages). The same line in a stored conversation: the two previews below (suveryn-tracker#314).
  { id: "85-sent-to-check", board: "85", lang: "nl", title: "Een verzonden vraag: waarom een bijlage nagekeken moet worden",
    render: () => <div className="conversation"><UserMessage turn={{ id: "t1", role: "user", text: "Welke erfdienstbaarheden rusten op het goed?", attachments: [
      { key: "a", filename: "Compromis_DeSmet.pdf", status: "ready" },
      { key: "b", filename: "Eigendomstitel_1998.pdf", status: "needs_review", reviewPages: [2], reviewKind: "page_coverage_low" },
      { key: "c", filename: "Brief_koper.pdf", status: "needs_review", reviewPages: [4], note: "Gelezen. Kijk dit document na: het bevat tekst die zich tot een AI richt." },
    ] }} /></div> },
  { id: "85-reopened-to-check", board: "85", lang: "nl", title: "Een heropend gesprek: een verzonden bijlage moet nog altijd nagekeken worden",
    setup: () => replace(TO_CHECK), render: app({ click: "Erfdienstbaarheden" }) },
  { id: "85-reader-to-check", board: "85", lang: "nl", title: "Een lezer van een gedeeld gesprek van een collega ziet het ook",
    setup: () => replace([...AS_READER_123, ...SHARED_TO_CHECK]), render: app({ click: "Samenvatting vergadering" }) },
  { id: "81-reader", board: "81", lang: "nl", title: "Een lezer: schakelt tussen versies, genereert niets",
    setup: () => replace([...AS_READER_123, ...VERSIONS]), render: app({ click: "Erfdienstbaarheden" }) },
  { id: "81-narrow", board: "81", lang: "nl", title: "Smal (390 px): de pijlen eerst, de acties als iconen", width: 390,
    setup: () => replace(VERSIONS), render: app({ click: "Menu openen" }, { click: "Erfdienstbaarheden" }) },
  // the band for its manager: Toegang wijzigen at its end (board 80)
  { id: "g20-confidential", board: "G20", lang: "nl", title: "Strikt vertrouwelijk dossier: de beheerder", setup: () => replace(MANAGES_118),
    render: app({ click: "Dossiers" }, { click: "118" }) },
  { id: "g20-confidential-member", board: "G20", lang: "nl", title: "Strikt vertrouwelijk dossier: een lid ziet wie het kan wijzigen",
    render: app({ click: "Dossiers" }, { click: "118" }) },
  { id: "g21-setting", board: "G21", lang: "nl", title: "Strikt vertrouwelijk uitzetten in Instellingen en leden",
    // the switch turned off, not yet saved: what that lifts in a grey note, Bewaren to apply it (board 24)
    render: () => <Steps steps={[{ click: "Strikt vertrouwelijk" }]}>
      <MembersDialog open kase={{ ...CASE_124, confidential: true, access: "restricted" }} canManage canHandOver officeWide onChanged={nothing} onClose={nothing} /></Steps> },
  // the case's settings (board 80): type, access and members in one dialog
  { id: "g80-settings", board: "G80", lang: "nl", title: "Instellingen en leden: de beheerder",
    render: () => <MembersDialog open kase={CASE_124} canManage canHandOver officeWide onChanged={nothing} onClose={nothing} /> },
  { id: "g80-settings-type", board: "G80", lang: "nl", title: "Het type gewijzigd, nog niet bewaard",
    render: () => <Steps steps={[{ click: "Verkoop" }, { click: "Schenking" }]}>
      <MembersDialog open kase={CASE_124} canManage canHandOver officeWide onChanged={nothing} onClose={nothing} /></Steps> },
  { id: "g80-settings-member", board: "G80", lang: "nl", title: "Instellingen en leden: een lid leest mee",
    render: () => <MembersDialog open kase={CASE_118} canManage={false} canHandOver={false} officeWide onChanged={nothing} onClose={nothing} /> },
  // the case's document language (board 82, suveryn-tracker#288): in the settings, where a run starts, on its summary
  { id: "82-settings", board: "82", lang: "nl", title: "Documenttaal: de beheerder, Automatisch",
    render: () => <MembersDialog open kase={CASE_124} canManage canHandOver officeWide onChanged={nothing} onClose={nothing} /> },
  { id: "82-settings-french", board: "82", lang: "nl", title: "Documenttaal: Français gekozen, nog niet bewaard",
    render: () => <Steps steps={[{ click: "Automatisch (uit de documenten)" }, { click: "Français" }]}>
      <MembersDialog open kase={CASE_124} canManage canHandOver officeWide onChanged={nothing} onClose={nothing} /></Steps> },
  { id: "82-settings-member", board: "82", lang: "nl", title: "Documenttaal: een lid leest mee",
    render: () => <MembersDialog open kase={{ ...CASE_118, document_language: "fr" }} canManage={false} canHandOver={false} officeWide
                                 onChanged={nothing} onClose={nothing} /> },
  { id: "82-menu", board: "82", lang: "nl", title: "Het playbookmenu: de documenttaal voor deze uitvoering", setup: () => replace(NO_RUN),
    render: app({ click: "124" }, { click: "Een playbook toepassen op dit dossier" }, { click: "Documenttaal" }) },
  { id: "82-summary", board: "82", lang: "nl", title: "De samenvatting: geschreven in", setup: () => replace(RUN_DONE),
    render: app({ click: "Akte-intake" }) },
  { id: "82-narrow-sheet", board: "82", lang: "nl", title: "Smal (390 px): de documenttaal in het blad van de +", width: 390,
    setup: () => replace(NO_RUN),
    render: app({ click: "Menu openen" }, { click: "Dossiers" }, { click: "124" }, { click: "Document, playbook of model" }, { click: "Documenttaal" }) },
  { id: "g80-no-playbook", board: "G80", lang: "nl", title: "Geen playbook voor dit type: de beheerder kan het type wijzigen", setup: () => replace(MANAGES_109),
    render: app({ click: "Dossiers" }, { click: "109" }, { click: "Een playbook toepassen op dit dossier" }) },
  { id: "g80-no-playbook-member", board: "G80", lang: "nl", title: "Geen playbook voor dit type: een lid",
    render: app({ click: "Dossiers" }, { click: "109" }, { click: "Een playbook toepassen op dit dossier" }) },
  { id: "g80-narrow-sheet", board: "G80", lang: "nl", title: "Smal (390 px): het blad van de +", width: 390, setup: () => replace(MANAGES_109),
    render: app({ click: "Menu openen" }, { click: "Dossiers" }, { click: "109" }, { click: "Document, playbook of model" }) },
  { id: "g21-filter", board: "G21", lang: "nl", title: "Dossieroverzicht: gefilterd op Strikt vertrouwelijk",
    render: app({ click: "Dossiers" }, { click: "Strikt vertrouwelijk" }) },
  { id: "g21-narrow", board: "G21", lang: "nl", title: "Smal (390 px): de band wordt korter", width: 390,
    render: app({ click: "Menu openen" }, { click: "Dossiers" }, { click: "118" }) },
  { id: "g15-narrow", board: "G15", lang: "nl", title: "Smal scherm (390 px): open op een telefoon", width: 390, render: app() },
  // P: a playbook in the conversation (Dutch, as the boards): deed intake in case 124, at its checkpoint
  { id: "p01-playbook", board: "P01", lang: "nl", title: "Een playbook in het gesprek", render: app({ click: "Akte-intake" }) },
  // a playbook's question box draws its files as a question's does (suveryn-tracker#330, board 13): one being read, one
  // to check, one that couldn't be read, with its reason and Another file
  { id: "p01-box-files", board: "P01", lang: "nl", title: "Documenten in het vraagvak van een playbook: dezelfde kaarten",
    render: app({ click: "Akte-intake" }, { drop: ["Compromis_DeSmet.pdf", "Bodemattest_scan.pdf", "Volmacht_koper.pdf"] }) },
  { id: "p01-suggested", board: "P01", lang: "nl", title: "Een document dat eerder kwam: voorgesteld, met één tik gegeven (#333)",
    setup: () => replace(RUN_SUGGESTING), render: app({ click: "Akte-intake" }) },
  { id: "p01-adjusting", board: "P01", lang: "nl", title: "Een gegeven aanpassen: het veld met zijn toetsen eronder",
    render: app({ click: "Akte-intake" }, { click: "Aanpassen" }) },
  { id: "p02-source", board: "P02", lang: "nl", title: "Op een bron geklikt",
    render: app({ click: "Akte-intake" }, { click: "Bron 1: Compromis_DeSmet.pdf, pagina 4" }) },
  { id: "p03-all-facts", board: "P03", lang: "nl", title: "Alle gegevens als naslag",
    render: app({ click: "Akte-intake" }, { click: "Alle 13 gegevens bekijken" }) },
  { id: "p04-start", board: "P04", lang: "nl", title: "1 · Starten vanuit de composer", setup: () => replace(NO_RUN),
    render: app({ click: "124" }, { click: "Een playbook toepassen op dit dossier" }) },
  { id: "p04-steer", board: "P04", lang: "nl", title: "2 · Sturen: het menu van de chip",
    render: app({ click: "Akte-intake" }, { click: "Akte-intake", nth: 1 }) },
  { id: "p04-reading", board: "P04", lang: "nl", title: "3 · Aan het lezen", setup: () => replace(RUN_READING), render: app({ click: "Akte-intake" }) },
  { id: "p04-paused", board: "P04", lang: "nl", title: "4 · Gepauzeerd", setup: () => replace(RUN_PAUSED), render: app({ click: "Akte-intake" }) },
  { id: "p04-stopped", board: "P04", lang: "nl", title: "5 · Gestopt", setup: () => replace(RUN_STOPPED), render: app({ click: "Akte-intake" }) },
  { id: "p04-cancelled", board: "P04", lang: "nl", title: "5 · Geannuleerd", setup: () => replace(RUN_CANCELLED), render: app({ click: "Akte-intake" }) },
  { id: "p04-failed", board: "P04", lang: "nl", title: "6 · Iets misgelopen", setup: () => replace(RUN_FAILED), render: app({ click: "Akte-intake" }) },
  { id: "p04-where", board: "P04", lang: "nl", title: "7 · Waar het staat: Dossiers", render: app({ click: "Dossiers" }) },
  { id: "p04-done", board: "P04", lang: "nl", title: "Klaar: bevestigd, met de samenvatting", setup: () => replace(RUN_DONE), render: app({ click: "Akte-intake" }) },
  { id: "p04-again", board: "P04", lang: "nl", title: "9 · Opnieuw: een nieuwe uitvoering, een nieuw gesprek", setup: () => replace(RUN_DONE),
    render: app({ click: "124" }, { click: "Een playbook toepassen op dit dossier" }) },
  { id: "p04-reader", board: "P04", lang: "nl", title: "8 · Een lezer volgt mee", setup: () => replace(AS_READER), render: app({ click: "Akte-intake" }) },
  // B: administration (Dutch, as the boards)
  { id: "b01-status", board: "B01", lang: "nl", title: "Status", render: admin("Status") },
  { id: "b01-attention", board: "B01", lang: "nl", title: "Status: vraagt aandacht (herstelsleutel niet getest)", setup: () => replace(KEY_TEST_DUE),
    render: admin("Status") },
  { id: "b01-cache-off", board: "B01", lang: "nl", title: "Status: promptcache uit (te weinig geheugen)", setup: () => replace(CACHE_OFF),
    render: admin("Status") },
  { id: "b83-references-found", board: "83", lang: "nl", title: "Status: een referentie gevonden (getypt \"7f3k92qd\")",
    render: admin("Status", { type: "7f3k92qd", into: "Referentie zoeken" }) },
  { id: "b83-references-not-found", board: "83", lang: "nl", title: "Status: geen referentie gevonden",
    render: admin("Status", { type: "zz9q4wtx", into: "Referentie zoeken" }) },
  { id: "b83-references-none", board: "83", lang: "nl", title: "Status: geen fouten met een referentie in 30 dagen",
    setup: () => replace(NO_REFERENCES), render: admin("Status") },
  { id: "b83-references-narrow", board: "83", lang: "nl", title: "Status: fouten met een referentie, smal (390 px)", width: 390,
    render: app({ click: "Menu openen" }, { click: "Account: Test Beheerder" }, { click: "Beheer" }, { click: "Status" },
                { scrollTo: "Fouten met een referentie" }) },
  { id: "b03-users", board: "B03", lang: "nl", title: "Gebruikers", render: admin("Gebruikers") },
  { id: "b03-switch-off", board: "B03", lang: "nl", title: "Gebruikers: een account uitschakelen, wie neemt de dossiers over",
    render: admin("Gebruikers", { click: "Acties voor Bram Goossens" }, { click: "Account uitschakelen…" }) },
  { id: "b03-temporary-password", board: "B03", lang: "nl", title: "Gebruikers: een tijdelijk wachtwoord, één keer te zien",
    setup: () => replace(PASSWORD_RESET),
    render: admin("Gebruikers", { click: "Acties voor Bram Goossens" }, { click: "Wachtwoord opnieuw instellen" }, { click: "Opnieuw instellen" }) },
  { id: "b05-cases", board: "B05", lang: "nl", title: "Dossiers", render: admin("Dossiers") },
  { id: "b06-playbooks", board: "B06", lang: "nl", title: "Playbooks", render: admin("Playbooks") },
  { id: "b07-usage", board: "B07", lang: "nl", title: "Verbruik", render: admin("Verbruik") },
  // a part that is down: calm, with Try again (suveryn-tracker#156)
  { id: "b07-usage-unavailable", board: "B07", lang: "nl", title: "Verbruik: niet te lezen, de database is even weg",
    setup: () => replace(USAGE_DOWN), render: admin("Verbruik") },
  { id: "b08-settings", board: "B08", lang: "nl", title: "Instellingen van het kantoor", render: admin("Instellingen") },
  { id: "b11-backups", board: "B11", lang: "nl", title: "Back-ups", render: admin("Back-ups") },
  { id: "b11-recovery-sheet", board: "B11", lang: "nl", title: "Back-ups: het herstelblad",
    render: admin("Back-ups", { click: "Herstelblad afdrukken" }) },
  // D01: the pattern, the four kinds
  { id: "d01-confirmation", board: "D01", title: "Confirmation: close a case",
    render: () => <CloseCaseDialog open kase={CASE_124} period="5y" onCloseCase={never} onCancel={nothing} /> },
  { id: "d01-choice", board: "D01", title: "Choice: keep your chat history",
    render: () => <SignOutDialog open onKeep={nothing} onDelete={never} onCancel={nothing} /> },
  { id: "d01-form", board: "D01", title: "Form: rename a conversation",
    render: () => <RenameConversationDialog conversation={CONVERSATION} onDone={nothing} onCancel={nothing} /> },
  { id: "d01-information", board: "D01", title: "Information: members of a case (not the manager)",
    render: () => <MembersDialog open kase={{ ...CASE_124, my_role: "contributor" }} canManage={false} canHandOver={false}
                                 officeWide={false} onChanged={nothing} onClose={nothing} /> },
  // D04: risky, busy, failed
  { id: "d04-risky", board: "D04", title: "Risky: delete a case, focus on Cancel",
    render: () => <DeleteCaseDialog open kase={CASE_124} onDelete={never} onCancel={nothing} /> },
  { id: "d04-busy", board: "D04", title: "Busy: deleting",
    render: () => <PressMain><DeleteCaseDialog open kase={CASE_124} onDelete={never} onCancel={nothing} /></PressMain> },
  { id: "d04-failed", board: "D04", title: "Failed: the reason under the text, the buttons back",
    render: () => <PressMain><DeleteCaseDialog open kase={CASE_124} onDelete={fails} onCancel={nothing} /></PressMain> },
  // a failure reads by what the person can do (suveryn-tracker#156): a part that is down is calm (above), a refusal full ink
  { id: "d04-refused", board: "D04", title: "Refused: full ink, the reason under the text, the buttons back",
    render: () => <PressMain><DeleteCaseDialog open kase={CASE_124} onDelete={refuses} onCancel={nothing} /></PressMain> },
  // D06: the manager's view of the members
  { id: "d06-members-manager", board: "D06", title: "Members of a case, as its manager",
    render: () => <MembersDialog open kase={CASE_124} canManage canHandOver officeWide onChanged={nothing} onClose={nothing} /> },
  // D11: tables (the access log is a list today, not a table: see the board)
  { id: "d11-users", board: "D11", title: "Administration › Users: the table",
    render: () => <AdminView me="u-test" onBack={nothing} initialPage="users" onLostAdministration={nothing} /> },
  { id: "d11-access-log", board: "D11", title: "Access log of a case",
    render: () => <AccessLogDialog open kase={CASE_124} onClose={nothing} /> },
];
