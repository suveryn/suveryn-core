/**
 * What the server says, worded for the reader (the handbook's decision of 12 November 2026, *Messages are codes*;
 * docs/design/messages.md). The server sends and stores a code with parameters, never a sentence: `{kind, code,
 * params}`, a code of the registry (`suveryn_harness/messages.json`, read here as it is). This module words it from
 * the language tables: the code's own words, else its area's, else its kind's. So a code newer than this screen still
 * gets a sentence in the reader's language, and the server's English `title` and `detail` are never shown.
 *
 * Two screens word codes, each for its own reader: the chat (`src/i18n/<lang>.ts`: every code but the web setup's)
 * and the appliance's web setup (`src/setup/i18n/<lang>.ts`: the `setup` area, suveryn-tracker#141). Both meet the
 * backup service's codes; those are worded once, in `src/i18n/backups/<lang>.ts` (#154). The appliance's console
 * words its own (the `network` and `bundle` areas, #160), in suveryn-appliance.
 */
import registry from "../../../harness/src/suveryn_harness/messages.json";
import { Unreachable } from "./gateway";
import type * as gateway from "../generated/gateway";

export type MessageCode = keyof typeof registry.codes;
export type MessageArea = (typeof registry.areas)[number];
/** The codes only the appliance's web setup says, and the ones the chat can meet: every other. */
export type SetupCode = Extract<MessageCode, `setup.${string}`>;
/** The backup service's codes: Administration › Backups and the web setup (a restore) both meet them. */
export type BackupCode = Extract<MessageCode, `backup.${string}`>;
/** The codes only the appliance's console says (its installer, and its screen after installation): a network
 *  setting it refuses, a bundle on the stick it can't trust. Worded in suveryn-appliance's `installer-text/<lang>.json`. */
export type ConsoleArea = "network" | "bundle";
export type ConsoleCode = Extract<MessageCode, `${ConsoleArea}.${string}`>;
export type ChatCode = Exclude<MessageCode, SetupCode | ConsoleCode>;
export type ChatArea = Exclude<MessageArea, "setup" | ConsoleArea>;
/** The four kinds, as the gateway's description lists them (suveryn-tracker#159): their words are typed against it. */
export type MessageKind = gateway.Message["kind"];
/** A code's parameters: raw numbers and ids, formatted and named here. */
export type Params = Record<string, string | number | null | undefined>;
/** A code's words: a sentence, or a message that takes the code's parameters by name (i18n/message.ts). */
export type Wording = string | WordingMessage;
type WordingMessage = { (values: Record<string, string | number | boolean>): string; readonly params: readonly string[] };
/** A message as it travels: in a Problem Details answer, inside an answer, or stored. */
export type Message = { kind?: string; code?: string; params?: Params | null };
/** A screen's words for codes, from its language file: each code's own, a code's words when a value it needs
 *  wasn't given, each area's, each kind's, and an unplanned failure's with its reference. All whole sentences. */
export type MessageWords = {
  messages: object; messagesBare: object; messageAreas: object;
  /** Some codes' words beside a control that tries again; the web setup has none. */
  messagesBesideRetry?: object; messagesBesideRetryBare?: object; messageKindsBesideRetry?: object;
  messageKinds: Record<MessageKind, string>; messageInternalRef: WordingMessage;
};

/** The wording with the parameters it asks for, or null when one of them wasn't given: a sentence never shows a gap. */
function worded(w: Wording | undefined, p: Params): string | null {
  if (!w) return null;
  if (typeof w === "string") return w;
  const values: Record<string, string | number> = {};
  for (const name of w.params) {
    const v = p[name];
    if (v === null || v === undefined || v === "") return null;
    values[name] = v;
  }
  return w(values);
}

/** The message in the reader's language: by its code, else its area, else its kind. */
export function messageText(msg: Message, m: MessageWords): string {
  const params = msg.params ?? {};
  const code = msg.code ?? "";
  const own = worded((m.messages as Record<string, Wording>)[code], params) ?? (m.messagesBare as Record<string, string>)[code];
  if (own) return own;
  const kind = (msg.kind ?? "refused") as MessageKind;
  const area = (m.messageAreas as Record<string, string>)[code.split(".")[0]];
  // an area's words say a refusal; a part that is down, or something unplanned, is said by its kind
  if (area && kind === "refused") return area;
  if (kind === "internal") return worded(m.messageInternalRef, params) ?? m.messageKinds.internal;
  return m.messageKinds[kind] ?? m.messageKinds.refused;
}

/** A failure's sentence beside a control that tries again (*Try again*, *Regenerate*): the code's own words in
 *  `text` give way to its words without "try again", which the control says (a thing is said once: chat-ui.md §1,
 *  suveryn-tracker#312). `text` may be the code's sentence or a screen's sentence around it ("Usage can't be shown
 *  right now. …"). A code with no such words, or a sentence that doesn't hold the code's own, is left as it is. */
export function besideRetry(text: string, msg: Message, m: MessageWords): string {
  const params = msg.params ?? {};
  const code = msg.code ?? "";
  const beside = (m.messagesBesideRetry ?? {}) as Record<string, Wording>;
  const besideBare = (m.messagesBesideRetryBare ?? {}) as Record<string, string>;
  const besideKind = (m.messageKindsBesideRetry ?? {}) as Partial<Record<MessageKind, string>>;
  // each way `messageText` may have said it, with its words for this place: the code's own, the code's without a value
  // it needs, an unplanned failure's with its reference, and a kind's own sentence
  const ways: [string | null | undefined, string | null | undefined][] = [
    [worded((m.messages as Record<string, Wording>)[code], params), worded(beside[code], params)],
    [(m.messagesBare as Record<string, string>)[code], besideBare[code]],
    [worded(m.messageInternalRef, params), worded(beside["system.internal"], params)],
    [m.messageKinds.unavailable, besideKind.unavailable],
    [m.messageKinds.internal, besideKind.internal],
  ];
  for (const [full, short] of ways) if (full && short && text.includes(full)) return text.replace(full, short);
  return text;
}

/** The general code a status stands for, for an answer that isn't the gateway's own (a proxy's 502, a page of HTML):
 *  the registry's `general`, which the server reads too. */
export function generalMessage(status: number): Message {
  const general = registry.general as { statuses: Record<string, MessageCode>; client: MessageCode; server: MessageCode };
  const code = general.statuses[String(status)] ?? (status >= 500 ? general.server : general.client);
  return { kind: registry.codes[code].kind, code, params: {} };
}

/** The message in an answer that isn't the one asked for: the gateway's Problem Details, else the status's general code. */
export function problemOf(status: number, body: unknown): Message {
  const b = body as Message | null;
  return b && typeof b === "object" && typeof b.code === "string" ? { kind: b.kind, code: b.code, params: b.params ?? {} } : generalMessage(status);
}

/** The line above the conversation, and which refreshes the screen makes by itself are failing now (by name). */
export type RefreshLine = { shown: string | null; own: string | null; failing: string[] };

/**
 * The line after the refresh `name` (suveryn-tracker#272). `shown` is what the line says, `own` what a refresh put
 * there. A refresh that failed: the gateway's words, said once (a line already standing stays); one that can't reach
 * the gateway leaves the line to the connection check. A refresh that works again takes the line away once no
 * refresh is failing any more, and only while the line is still the refreshes' own: a failure that goes on keeps
 * the line up, steadily. Once the line is cleared or taken by another message, what failed is forgotten, so a read
 * made only once can't hold a later line up.
 */
export function afterRefresh(line: RefreshLine, name: string, failure: Error | null,
                             words: { refreshFailed: (v: { why: string }) => string }): RefreshLine {
  if (failure instanceof Unreachable) return line;
  // a line the refreshes no longer hold (the person acted, another message took it): what failed is forgotten with it
  if (line.shown === null || line.shown !== line.own) line = { ...line, own: null, failing: [] };
  if (failure === null) {
    const failing = line.failing.filter((n) => n !== name);
    return failing.length === 0 && line.shown !== null && line.shown === line.own
      ? { shown: null, own: null, failing } : { ...line, failing };
  }
  if (line.shown !== null && line.own === null) return line;  // another message stands: it isn't replaced
  const failing = line.failing.includes(name) ? line.failing : [...line.failing, name];
  if (line.shown !== null) return { ...line, failing };
  const said = words.refreshFailed({ why: failure.message });
  return { shown: said, own: said, failing };
}

/** The message a failure carries (suveryn-tracker#156): the gateway's (an `HttpError`'s problem, a stream's failure),
 *  through a failure a screen said in its own words (`new Error(words, { cause })`); a broken connection is a part
 *  that is down (`system.unavailable`); a sentence of the screen's own is a refusal; anything else is one nobody
 *  planned for. Duck-typed, so this module needs nothing of the code that calls the gateway. */
export function failureOf(failure: unknown): Message {
  for (let f = failure, depth = 0; f != null && depth < 5; f = (f as { cause?: unknown }).cause, depth++) {
    const carried = (f as { problem?: Message; failure?: Message }).problem ?? (f as { failure?: Message }).failure;
    if (carried && typeof carried.code === "string") return carried;
    if (f instanceof Unreachable) return { kind: "unavailable", code: "system.unavailable", params: {} };
  }
  if (typeof failure === "string") return { kind: "refused", code: "request.invalid", params: {} };
  return { kind: "internal", code: "system.internal", params: {} };
}

/** The message a failed answer keeps on its turn (`failure`), so the screen can word it again later, beside
 *  *Regenerate* too: the gateway's own, whether the answer failed mid-stream (a `StreamFailure`'s `failure`) or was
 *  refused before it started (an `HttpError`'s `problem`); none for a failure that carries no message
 *  (suveryn-tracker#312). */
export function messageKept(failure: unknown): Message | undefined {
  const carried = (failure as { failure?: Message; problem?: Message } | null)?.failure ?? (failure as { problem?: Message } | null)?.problem;
  return carried && typeof carried.code === "string" ? carried : undefined;
}

/** How a notice says a message, by what the person can do (the founder's choice on #156, "Icon + ink, calm when
 *  down"; the brand has no red and no yellow: the icon and the ink carry the meaning). `tone`: full ink, or the calm
 *  note for a part that is down. `retry`: the registry says trying again can help, so Try again is offered where the
 *  screen has something to try again. A kind this version doesn't know reads as a refusal. */
export type NoticeLook = { tone: "error" | "note"; icon: "alert" | "down" | "warning"; retry: boolean };
export function noticeOf(msg: Message): NoticeLook {
  const retry = (registry.codes as Record<string, { retry?: boolean }>)[msg.code ?? ""]?.retry === true;
  switch (msg.kind) {
    case "unavailable": return { tone: "note", icon: "down", retry };
    case "warning": return { tone: "error", icon: "warning", retry: false };
    case "internal": return { tone: "error", icon: "alert", retry };
    default: return { tone: "error", icon: "alert", retry };
  }
}
