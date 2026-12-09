/**
 * The interface language kept on the person's account (suveryn-tracker#128): Keycloak's `locale`, which the gateway
 * says in who is signed in (`Me.language`) and keeps when the account menu's *Language* is chosen.
 *
 * - **Opening:** the page opens in the account's language, on any computer. When this browser holds a choice of this
 *   person's that the account didn't keep (the sign-in service refused it, or couldn't be reached), the page opens in
 *   that one, as it said when the choice was made, and gives it to the account again (`keepUnkept`): unless the
 *   account's language changed since, on another computer or Keycloak's sign-in page, which then counts and the note
 *   goes. Noted per person, so someone else signing in on this browser follows their own account.
 * - **Choosing:** the page switches at once, then the account keeps it. Choices go to the account one after the other,
 *   so the last one chosen is the one it ends with; only the last one's outcome is said.
 */
import { setLang, type Lang } from "../i18n";

// {"sub", "lang", "was"}: chosen here and not kept on that person's account yet; `was` the account's language then
const UNKEPT = "suveryn.lang.unkept";

type Keep = (language: Lang) => Promise<void>;
type Noted = { lang: Lang; was: Lang | null };

function notedFor(sub: string): Noted | null {
  try {
    const n = JSON.parse(localStorage.getItem(UNKEPT) ?? "null") as { sub?: unknown; lang?: unknown; was?: unknown } | null;
    return n && n.sub === sub && typeof n.lang === "string" ? { lang: n.lang as Lang, was: typeof n.was === "string" ? n.was as Lang : null } : null;
  } catch { return null; }  // storage blocked, or something else under the key: nothing noted
}

function note(sub: string, noted: Noted | null): void {
  try {
    if (noted) localStorage.setItem(UNKEPT, JSON.stringify({ sub, ...noted }));
    else if (notedFor(sub) !== null) localStorage.removeItem(UNKEPT);
  } catch { /* this page only */ }
}

/** This person's choice the account didn't keep, while the account still says what it said then; a note the account
 *  has moved on from goes. */
function unkept(sub: string, account: Lang | null | undefined): Lang | null {
  const noted = notedFor(sub);
  if (noted && noted.was !== (account ?? null)) { note(sub, null); return null; }
  return noted?.lang ?? null;
}

/** The language to open in for this person: a choice of theirs this browser holds and the account didn't keep, else
 *  their account's. Null: keep what the page has (this browser's choice, else its languages). */
export function openingLanguage(sub: string, account: Lang | null | undefined): Lang | null {
  return unkept(sub, account) ?? account ?? null;
}

let latest = 0;
let queue: Promise<unknown> = Promise.resolve();
/** The next choice waits for this one, whatever its outcome: the outcome itself is said through the choice's own
 *  promise (chooseLanguage, keepUnkept), never here. */
const after = (call: Promise<unknown>): Promise<unknown> => call.then(() => undefined, () => undefined);

/** A language chosen in the account menu, the account's language being `account`: the page switches now; then the
 *  account keeps it. Resolves with whether it did (and why not), or with null when a later choice was made meanwhile,
 *  whose outcome is the one to say. */
export function chooseLanguage(sub: string, language: Lang, keep: Keep, account: Lang | null | undefined):
    Promise<{ kept: true } | { kept: false; error: Error } | null> {
  const mine = ++latest;
  setLang(language);
  note(sub, { lang: language, was: notedFor(sub)?.was ?? account ?? null });  // until the account says it kept it
  const kept = queue.then(() => keep(language));
  queue = after(kept);
  return kept.then(() => {
    if (mine !== latest) return null;
    note(sub, null);
    return { kept: true } as const;
  }, (e: unknown) => (mine === latest ? { kept: false, error: e instanceof Error ? e : new Error(String(e)) } as const : null));
}

/** At opening, the account's language being `account`: a choice of this person's that this browser holds and the
 *  account didn't keep is given to the account again. Resolves with the language once kept, else null (nothing noted,
 *  the account moved on, or still not kept: the page keeps it, and says nothing again). */
export async function keepUnkept(sub: string, keep: Keep, account: Lang | null | undefined): Promise<Lang | null> {
  const language = unkept(sub, account);
  if (language === null) return null;
  const mine = latest;
  const kept = queue.then(() => keep(language));
  queue = after(kept);
  try { await kept; } catch { return null; }
  if (mine !== latest || notedFor(sub)?.lang !== language) return null;  // chosen again meanwhile: that one counts
  note(sub, null);
  return language;
}
