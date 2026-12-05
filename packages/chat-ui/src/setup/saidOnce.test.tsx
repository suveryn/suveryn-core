// @vitest-environment node
/**
 * A thing is said once on a step of the web setup (suveryn-tracker#316, the rule of docs/design/chat-ui.md §1):
 * each pair below was said twice; the test fails when the second saying comes back, in any language.
 */
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { TEXT } from "./i18n";
import { Support } from "./steps/Support";
import { Welcome } from "./steps/Welcome";

/** Per language, the words that belong to the other place on the screen. */
const WORDS = {
  en: { installed: "installation", account: "administrator", untilDone: "until", backedUp: "backed up", publicHalf: "public", retry: "try again", signIn: "sign in", takes: "takes" },
  nl: { installed: "installatie", account: "beheerder", untilDone: "tot de", backedUp: "geback-upt", publicHalf: "publieke", retry: "probeer", signIn: "meld u aan", takes: "neemt" },
  fr: { installed: "installation", account: "administrateur", untilDone: "jusqu", backedUp: "sauvegardé", publicHalf: "publique", retry: "réessaye", signIn: "connectez", takes: "prend" },
} as const;

describe.each(["en", "nl", "fr"] as const)("the web setup says a thing once (%s)", (lang) => {
  const t = TEXT[lang];
  const w = WORDS[lang];
  const has = (text: string, word: string) => text.toLowerCase().includes(word);

  it("the network step leaves what was set at installation to the heading that says it", () => {
    expect(has(t.networkLead, w.installed)).toBe(false);
  });
  it("the welcome's lead leaves the steps to the list under it, and its notice leaves 'until setup finishes' to its title", () => {
    expect(has(t.welcomeLead, w.account)).toBe(false);
    expect(has(t.welcomeOpenText, w.untilDone)).toBe(false);
  });
  it("choosing backups later leaves 'no backups until then' to the notice", () => {
    expect(has(t.laterDesc, w.backedUp)).toBe(false);   /* the notice's title: "No backups until you set them up" */
  });
  it("the recovery key's option leaves the public half to the lead", () => {
    expect(has(t.recoveryKeyDesc, w.publicHalf)).toBe(false);
    expect(has(t.recoveryLead, w.publicHalf)).toBe(true);
  });
  it("a setup that stopped leaves trying again to the button", () => {
    expect(has(t.messages["setup.provisioning_failed"]({ step: "x" }), w.retry)).toBe(false);
    expect(has(t.messagesBare["setup.provisioning_failed"], w.retry)).toBe(false);
  });
  it("the closed page leaves signing in to its heading and link", () => {
    expect(has(t.closedText, w.signIn)).toBe(false);
  });
  it("a restore's row leaves the name it takes to the notice", () => {
    expect(has(t.restoreRenamed({ now: "x" }), w.takes)).toBe(false);
    expect(has(t.restoreReplacesText, w.takes)).toBe(true);
  });
});

describe("the web setup's screens", () => {
  it("the welcome names each step once", () => {
    const html = renderToStaticMarkup(<Welcome onStart={() => {}} onRestore={() => {}} headingId="h" />);
    expect(html.match(/administrator/gi)).toHaveLength(1);
  });
  it("the support step says to scan the code once", () => {
    const state = { name: "suveryn-4f2a", answers: {}, usb_disks: [], restore: null,
                    appliance: { id: "7f3c9a2e-41b8-4d0e-9a6c-2e5d18b07f41", fingerprint: "SHA256:42a9e1f07c3d5b6a8e2f1c0d" } } as never;
    const html = renderToStaticMarkup(<Support state={state} onBack={() => {}} onDone={() => {}} headingId="h" />);
    expect(html).toContain("setup-qr");   /* the code is on the screen */
    expect(html).not.toContain("figcaption");
    expect(html.match(/scan /gi)).toHaveLength(1);
  });
});
