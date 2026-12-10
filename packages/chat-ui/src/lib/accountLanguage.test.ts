import { beforeEach, describe, expect, it, vi } from "vitest";

function fakeStorage() {
  const items = new Map<string, string>();
  return { getItem: (k: string) => items.get(k) ?? null, setItem: (k: string, v: string) => { items.set(k, v); },
           removeItem: (k: string) => { items.delete(k); } };
}

/** A sign-in service that keeps what it is sent, or refuses; its answers come when the test says. */
function account(refuse = false) {
  const kept: string[] = [];
  const waiting: (() => void)[] = [];
  const keep = (language: string) => new Promise<void>((resolve, reject) => {
    waiting.push(() => { if (refuse) reject(new Error("The sign-in service refused it.")); else { kept.push(language); resolve(); } });
  });
  const tick = () => new Promise((r) => setTimeout(r));
  const answer = async () => {  // every call made by now, and those they lead to, answered in order
    for (let quiet = 0; quiet < 3; quiet++) { await tick(); while (waiting.length) { quiet = 0; waiting.shift()!(); await tick(); } }
  };
  return { kept, keep, answer, set refusing(on: boolean) { refuse = on; } };
}

const load = async () => { vi.resetModules(); return { ...(await import("./accountLanguage")), ...(await import("../i18n")) }; };

describe("the language kept on the account (suveryn-tracker#128)", () => {
  beforeEach(() => { vi.stubGlobal("localStorage", fakeStorage()); });

  it("opens in the account's language; with none, the page keeps what it has", async () => {
    const { openingLanguage } = await load();
    expect(openingLanguage("anne", "nl")).toBe("nl");
    expect(openingLanguage("anne", null)).toBeNull();
    expect(openingLanguage("anne", undefined)).toBeNull();
  });

  it("switches at once, keeps the choice on the account, and then follows the account again", async () => {
    const { chooseLanguage, openingLanguage, lang } = await load();
    const kc = account();
    const done = chooseLanguage("anne", "fr", kc.keep, "en");
    expect(lang()).toBe("fr");  // before the account has answered
    await kc.answer();
    expect(await done).toEqual({ kept: true });
    expect(kc.kept).toEqual(["fr"]);
    expect(openingLanguage("anne", "fr")).toBe("fr");
  });

  it("a choice the account didn't keep stays on this browser, is said, and is given to the account again later", async () => {
    const { chooseLanguage, keepUnkept, openingLanguage, lang } = await load();
    const kc = account(true);
    const done = chooseLanguage("anne", "nl", kc.keep, "en");
    await kc.answer();
    const outcome = await done;
    expect(outcome && !outcome.kept && outcome.error.message).toBe("The sign-in service refused it.");
    expect(lang()).toBe("nl");
    // the next opening: the account still says English, the page opens in Nederlands and tries again
    expect(openingLanguage("anne", "en")).toBe("nl");
    const again = keepUnkept("anne", kc.keep, "en");
    await kc.answer();
    expect(await again).toBeNull();  // still refused: nothing said again, the page keeps it
    expect(openingLanguage("anne", "en")).toBe("nl");
    kc.refusing = false;
    const third = keepUnkept("anne", kc.keep, "en");
    await kc.answer();
    expect(await third).toBe("nl");
    expect(kc.kept).toEqual(["nl"]);
    expect(openingLanguage("anne", "nl")).toBe("nl");
  });

  it("what this browser notes for one person doesn't hold back someone else's account", async () => {
    const { chooseLanguage, keepUnkept, openingLanguage } = await load();
    const kc = account(true);
    const done = chooseLanguage("anne", "nl", kc.keep, "en");
    await kc.answer();
    await done;
    expect(openingLanguage("bob", "fr")).toBe("fr");
    expect(await keepUnkept("bob", kc.keep, "fr")).toBeNull();  // nothing of Bob's to give again: Anne's is never sent for him
  });

  it("a choice not kept here gives way to one the account kept since, on another computer or the sign-in page", async () => {
    const { chooseLanguage, keepUnkept, openingLanguage } = await load();
    const kc = account(true);
    const done = chooseLanguage("anne", "fr", kc.keep, "en");  // Keycloak away on this computer
    await kc.answer();
    await done;
    // Nederlands chosen on another computer and kept: the account says nl now
    expect(openingLanguage("anne", "nl")).toBe("nl");
    kc.refusing = false;
    expect(await keepUnkept("anne", kc.keep, "nl")).toBeNull();
    expect(kc.kept).toEqual([]);  // the old choice is never sent over the newer one
    expect(openingLanguage("anne", "en")).toBe("en");  // and the note is gone
  });

  it("on a shared browser, a person opens in their own unkept choice, not in the last person's language", async () => {
    const { chooseLanguage, openingLanguage, setLang, lang } = await load();
    const kc = account(true);
    const done = chooseLanguage("anne", "nl", kc.keep, "en");
    await kc.answer();
    await done;
    setLang(openingLanguage("bob", "fr")!);  // Bob signs in here: his account's French
    expect(lang()).toBe("fr");
    expect(openingLanguage("anne", "en")).toBe("nl");  // Anne again: her own choice, still not kept
  });

  it("two choices in a row: the account ends with the last one, and only its outcome is said", async () => {
    const { chooseLanguage, lang } = await load();
    const kc = account();
    const first = chooseLanguage("anne", "nl", kc.keep, "en");
    const second = chooseLanguage("anne", "fr", kc.keep, "en");
    expect(lang()).toBe("fr");
    await kc.answer();
    expect([await first, await second]).toEqual([null, { kept: true }]);
    expect(kc.kept).toEqual(["nl", "fr"]);  // one after the other, in the order chosen
  });

  it("without storage, the choice still switches the page and goes to the account", async () => {
    const blocked = () => { throw new Error("blocked"); };
    vi.stubGlobal("localStorage", { getItem: blocked, setItem: blocked, removeItem: blocked });
    const { chooseLanguage, openingLanguage, lang } = await load();
    const kc = account();
    const done = chooseLanguage("anne", "fr", kc.keep, "en");
    await kc.answer();
    expect([lang(), await done, openingLanguage("anne", "fr")]).toEqual(["fr", { kept: true }, "fr"]);
  });
});
