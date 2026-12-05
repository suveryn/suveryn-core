/**
 * The references on Status (suveryn-tracker#296; docs/design/admin.md, Status; board 83): a failure nobody planned
 * for gives a person a short reference ("7F3K-92QD") to read to the administrator, who finds it here. The server
 * keeps them 30 days (GET /v1/admin/references, #294) with their log line (#300): what Copy puts on the clipboard,
 * never on the screen.
 */
import type { FailureReference } from "../api";
import type { Messages } from "../i18n";
import * as fmt from "../i18n/format";
import { worded } from "./listed";

/** A reference as typed, the way it is compared: upper case, letters and digits only ("7f3k 92qd" is "7F3K92QD").
 *  The server's `references.normalised` does the same (any script's letters and digits, as Python's isalnum);
 *  reference_cases.json tests both. */
export const normalised = (typed: string): string => typed.toUpperCase().replace(/[^\p{L}\p{N}]/gu, "");

/** The references whose own matches what is typed so far, from one character on; all of them for nothing typed. */
export function found(references: FailureReference[], typed: string): FailureReference[] {
  const q = normalised(typed);
  return q ? references.filter((r) => normalised(r.ref).includes(q)) : references;
}

const WHOLE = 8; // a reference's letters and digits ("7F3K92QD")

/** The reference to ask the server for, or null: a whole one typed, not among those listed (the server lists the
 *  newest 500 and keeps more), and not answered before in this visit, so a mistyped one is asked once, never
 *  again (the screen forgets a question the server didn't answer). */
export function toAsk(typed: string, listed: FailureReference[], asked: ReadonlySet<string>): string | null {
  const q = normalised(typed);
  return q.length === WHOLE && !asked.has(q) && found(listed, typed).length === 0 ? q : null;
}

/** What was typed, as a reference is written ("7f3k92qd" is "7F3K-92QD"): for "No reference … in the last 30 days". */
export function asWritten(typed: string): string {
  const q = normalised(typed);
  return q.length > 4 ? `${q.slice(0, 4)}-${q.slice(4)}` : q;
}

/** What Copy puts on the clipboard: the reference and its log line, labelled in the reader's language, as plain
 *  text to send to whoever supports the appliance (the decision Messages are codes, rule 5). The log part as the
 *  server has it: the request as its route, the exception's type and where it was raised; never its message. A
 *  line the server doesn't know (a reference handed over before #300) is left out. */
export function clipboardText(r: FailureReference, m: Messages, zone: string): string {
  const where = r.error && r.where ? m.referenceRaisedIn({ error: r.error, where: r.where }) : r.error ?? r.where;
  const log = [r.request, where].filter(Boolean).join(" · ");
  return [
    `${m.referenceClipboard.reference}: ${r.ref}`,
    `${m.referenceClipboard.when}: ${fmt.date(r.at, undefined, zone)}, ${fmt.timeWithSeconds(r.at, undefined, zone)} (${zone})`,
    `${m.referenceClipboard.part}: ${worded(m.referencePart, r.part, m.unknownValue)}`,
    r.version ? `${m.referenceClipboard.version}: ${r.version}` : "",
    log ? `${m.referenceClipboard.log}: ${log}` : "",
  ].filter(Boolean).join("\n");
}
