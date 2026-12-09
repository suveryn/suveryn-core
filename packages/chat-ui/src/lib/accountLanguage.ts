/**
 * The interface language kept on the person's account (suveryn-tracker#128): Keycloak's `locale`, which the gateway
 * says in who is signed in (`Me.language`) and keeps when the account menu's *Language* is chosen.
 *
 * - **Opening:** the page opens in the account's language, on any computer. Not when this browser holds a choice the
 *   account didn't keep (the sign-in service refused it, or couldn't be reached): that one stays here, as the page said
 *   when it was made, and is tried again at the next opening (`keepUnkept`). Noted per person, so someone else signing
 *   in on this browser follows their own account.
 * - **Choosing:** the page switches at once, then the account keeps it. Choices go to the account one after the other,
 *   so the last one chosen is the one it ends with; only the last one's outcome is said.
 */
import { setLang, type Lang } from "../i18n";

const UNKEPT = "suveryn.lang.unkept";  // {"sub": …, "lang": …}: chosen here, not kept on that person's account yet

type Keep = (language: Lang) => Promise<void>;

function unkeptFor(sub: string): Lang | null {
  try {
    const noted = JSON.parse(localStorage.getItem(UNKEPT) ?? "null") as { sub?: unknown; lang?: unknown } | null;
    return noted && noted.sub === sub && typeof noted.lang === "string" ? (noted.lang as Lang) : null;
  } catch { return null; }  // storage blocked, or something else under the key: nothing noted
}

function note(sub: string, language: Lang | null): void {
  try {
    if (language) localStorage.setItem(UNKEPT, JSON.stringify({ sub, lang: language }));
    else if (unkeptFor(sub) !== null) localStorage.removeItem(UNKEPT);
  } catch { /* this page only */ }
}

/** The language to open in for this person: their account's, unless this browser holds a choice of theirs the account
 *  didn't keep. Null: keep what the page has (this browser's choice, else its languages). */
export function openingLanguage(sub: string, account: Lang | null | undefined): Lang | null {
  return account && unkeptFor(sub) === null ? account : null;
}

let latest = 0;
let queue: Promise<unknown> = Promise.resolve();
/** The next choice waits for this one, whatever its outcome: the outcome itself is said through the choice's own
 *  promise (chooseLanguage, keepUnkept), never here. */
const after = (call: Promise<unknown>): Promise<unknown> => call.then(() => undefined, () => undefined);

/** A language chosen in the account menu: the page switches now; then the account keeps it. Resolves with whether it
 *  did (and why not), or with null when a later choice was made meanwhile, whose outcome is the one to say. */
export function chooseLanguage(sub: string, language: Lang, keep: Keep): Promise<{ kept: true } | { kept: false; error: Error } | null> {
  const mine = ++latest;
  setLang(language);
  note(sub, language);  // until the account says it kept it
  const kept = queue.then(() => keep(language));
  queue = after(kept);
  return kept.then(() => {
    if (mine !== latest) return null;
    note(sub, null);
    return { kept: true } as const;
  }, (e: unknown) => (mine === latest ? { kept: false, error: e instanceof Error ? e : new Error(String(e)) } as const : null));
}

/** At opening: a choice this browser holds that the account didn't keep is given to the account again. Resolves with
 *  the language once kept, else null (nothing noted, or still not kept: the page keeps it, and says nothing again). */
export async function keepUnkept(sub: string, keep: Keep): Promise<Lang | null> {
  const language = unkeptFor(sub);
  if (language === null) return null;
  const mine = latest;
  const kept = queue.then(() => keep(language));
  queue = after(kept);
  try { await kept; } catch { return null; }
  if (mine !== latest || unkeptFor(sub) !== language) return null;  // chosen again meanwhile: that one counts
  note(sub, null);
  return language;
}
