import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import JSZip from "jszip";
import { beforeAll, describe, expect, it } from "vitest";
import { readAll, type Folders, type Tables } from "./read";

/** Folders shaped like the checkouts and an unpacked Keycloak, with a sentence or two in each place. */
function put(root: string, files: Record<string, string>): void {
  for (const [path, body] of Object.entries(files)) {
    mkdirSync(dirname(join(root, path)), { recursive: true });
    writeFileSync(join(root, path), body);
  }
}

async function jar(path: string, files: Record<string, string>): Promise<void> {
  const zip = new JSZip();
  for (const [name, body] of Object.entries(files)) zip.file(name, body);
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, await zip.generateAsync({ type: "nodebuffer" }));
}

let folders: Folders;
const tables: Tables = {
  chat: { en: { hello: "Hello", messages: { "backup.busy": "Busy." } }, target: { hello: "Hallo", messages: { "backup.busy": "Bezig." } }, notes: {} },
  setup: { en: { messages: { "backup.busy": "Busy." }, step: "Step" }, target: { messages: { "backup.busy": "Bezig." }, step: "Stap" }, notes: {} },
  backups: { en: { "backup.busy": "Busy." }, target: { "backup.busy": "Bezig." } },
};

beforeAll(async () => {
  const root = mkdtempSync(join(tmpdir(), "suveryn-texts-"));
  folders = { core: join(root, "core"), appliance: join(root, "appliance"), packs: join(root, "packs"), keycloak: join(root, "keycloak-26.8.2") };
  const pack = { "text/en.json": '{"p":{"title":"Deed"}}', "text/nl.json": '{"p":{"title":"Akte"}}' };
  put(folders.core, {
    ...Object.fromEntries(Object.entries(pack).map(([p, b]) => [`packages/playbooks/src/suveryn_playbooks/core_pack/${p}`, b])),
    "packages/playbooks/src/suveryn_playbooks/core_pack/calendar.yaml": "name:\n  en: Weekdays\n  nl: weekdagen\nworkdays: [mon]\n",
    "packages/api-gateway/src/suveryn_api_gateway/lang/en.json": '{"_about":"Summary words.","done":"Done"}',
    "packages/api-gateway/src/suveryn_api_gateway/lang/nl.json": '{"done":"Klaar"}',
  });
  put(folders.packs, Object.fromEntries(Object.entries(pack).map(([p, b]) => [`be-notary/${p}`, b])));
  put(folders.appliance, {
    "provision/versions.json": '{"keycloak":{"version":"26.8.2"}}',
    "keycloak/theme/src/suveryn/login/messages/messages_en.properties": "suverynTagline=AI\norganization.select=Pick one\n",
    "keycloak/theme/src/suveryn/login/messages/messages_nl.properties": "suverynTagline=AI\n",
    "keycloak/theme/src/suveryn/login/login.ftl": '<#import "field.ftl" as f>${msg("doLogIn")} ${msg("rememberMe")}',
    "keycloak/theme/src/suveryn/account/messages/messages_en.properties": "",
    "keycloak/theme/src/suveryn/email/messages/messages_en.properties": "emailTestSubject=Test\n",
    "image/mkosi/mkosi.extra/usr/lib/suveryn/installer-text/en.json": '{"_about":"Installer.","c1":"Start"}',
    "image/mkosi/mkosi.extra/usr/lib/suveryn/installer-text/nl.json": '{"c1":"Begin"}',
  });
  const lib = join(folders.keycloak, "lib", "lib", "main");
  await jar(join(lib, "org.keycloak.keycloak-themes-26.8.2.jar"), {
    "theme/keycloak.v2/login/field.ftl": '${msg("username")}',
    "theme/keycloak.v2/login/login-update-password.ftl": '<@buttons.button label="doSubmit"/>',
    "theme/base/login/messages/messages_en.properties": "doLogIn=Sign In\nusername=Username\nrememberMe=Remember me\ndoSubmit=Submit\ninvalidUserMessage=Invalid username or password.\nunused=Unused\n",
    "theme/base/login/messages/messages_nl.properties": "doLogIn=Inloggen\nusername=Gebruikersnaam\n",
    "theme/base/email/messages/messages_en.properties": "emailTestSubject=[KEYCLOAK] - SMTP test message\npasswordResetSubject=Reset password\n",
  });
  await jar(join(lib, "org.keycloak.keycloak-account-ui-26.8.2.jar"), {
    "theme/keycloak.v3/account/messages/messages_en.properties": "signingIn=Signing in\n",
  });
});

describe("reading every place for a review (suveryn-tracker#148)", () => {
  it("reads each part, a shared sentence once by its own file, and says how many each gave", async () => {
    const { entries, parts } = await readAll(folders, tables, "nl");
    expect(parts.map(([p, n]) => [p.replace(/ \(.*\)$/, ""), n])).toEqual([
      ["core's packs", 2], ["suveryn-packs", 1], ["the gateway's words", 1], ["the chat", 2], ["the sign-in pages", 5],
      ["the account console", 1], ["the e-mails", 2], ["the web setup", 1], ["the installer", 1]]);
    const id = (e: { file: string; path: string[] }) => `${e.file}#${e.path.join("/")}`;
    expect(entries.map(id)).toEqual(expect.arrayContaining([
      "core:packages/playbooks/src/suveryn_playbooks/core_pack/text/nl.json#p/title",
      "core:packages/playbooks/src/suveryn_playbooks/core_pack/calendar.yaml#name/nl",
      "packs:be-notary/text/nl.json#p/title",
      "core:packages/chat-ui/src/i18n/backups/nl.ts#backup.busy",
      "appliance:keycloak/theme/src/suveryn/login/messages/messages_nl.properties#doLogIn",
      "appliance:image/mkosi/mkosi.extra/usr/lib/suveryn/installer-text/nl.json#c1",
    ]));
    // the sign-in pages' words: the templates' (here doLogIn, username, a button's label), the notices, ours; not what the
    // realm switches off, Keycloak's (rememberMe) or ours (an organization's)
    expect(entries.filter((e) => e.place === "login").map((e) => e.path[0]).sort())
      .toEqual(["doLogIn", "doSubmit", "invalidUserMessage", "suverynTagline", "username"]);
  });

  it("stops at a part that reads nothing, or a Keycloak other than the one the appliance pins", async () => {
    await expect(readAll({ ...folders, packs: join(folders.packs, "be-notary") }, tables, "nl")).rejects.toThrow(/^suveryn-packs .*: no sentences read/);
    await expect(readAll({ ...folders, appliance: join(folders.appliance, "keycloak") }, tables, "nl")).rejects.toThrow(/isn't there/);
    put(folders.appliance, { "provision/versions.json": '{"keycloak":{"version":"26.9.0"}}' });
    await expect(readAll(folders, tables, "nl")).rejects.toThrow("the appliance pins 26.9.0");
    put(folders.appliance, { "provision/versions.json": '{"keycloak":{"version":"26.8.2"}}' });
  });
});
