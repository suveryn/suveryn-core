/**
 * Every part's sentences for one language, read from the checkouts side by side (suveryn-tracker#148): core,
 * suveryn-appliance, suveryn-packs, and the Keycloak release the appliance pins, unpacked. The chat's and the web
 * setup's tables are code: the caller loads them and hands them in. Reads only.
 *
 * A part that yields nothing stops the export with what it looked for: a wrong folder would otherwise leave a whole
 * part out of the workbook without a word. A sentence two parts share (the backup service's words, in the chat and the
 * web setup) is read once, by its own file.
 */
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import JSZip from "jszip";
import keycloakWords from "./keycloak.json";
import {
  calendarEntries, installerEntries, jsonEntries, keycloakEntries, packEntries, tableEntries, templateKeys,
  type Entry, type Shared,
} from "./sources";

export type Folders = { core: string; appliance: string; packs: string; keycloak: string };
type Table = Record<string, unknown>;
/** The chat's and the web setup's tables with their notes, and the backup service's words they both spread in. */
export type Tables = {
  chat: { en: unknown; target: unknown; notes: unknown };
  setup: { en: unknown; target: unknown; notes: unknown };
  backups: { en: Table; target: Table };
};
/** How many sentences each part gave, in reading order. */
export type Parts = [string, number][];

const PLAYBOOKS = "packages/playbooks/src/suveryn_playbooks";
const GATEWAY = "packages/api-gateway/src/suveryn_api_gateway/lang";
const THEME = "keycloak/theme/src/suveryn";
const INSTALLER = "image/mkosi/mkosi.extra/usr/lib/suveryn/installer-text";

const text = (path: string): string | undefined => (existsSync(path) ? readFileSync(path, "utf8") : undefined);
const json = (path: string): Table | undefined => {
  const t = text(path);
  return t === undefined ? undefined : JSON.parse(t);
};
function need<T>(what: string, value: T | undefined, path: string): T {
  if (value === undefined) throw new Error(`${what}: ${path} isn't there`);
  return value;
}

/** A pack folder's text and calendar, for each pack under `root` (`<pack>/text/en.json`). */
function packs(repo: string, root: string, base: string, lang: string): Entry[] {
  if (!existsSync(root)) return [];
  return readdirSync(root, { withFileTypes: true }).filter((d) => d.isDirectory() && existsSync(join(root, d.name, "text", "en.json")))
    .flatMap((d) => {
      const at = (p: string) => `${repo}:${base ? `${base}/` : ""}${d.name}/${p}`;
      const calendar = text(join(root, d.name, "calendar.yaml"));
      const named = calendar === undefined ? [] : calendarEntries(at("calendar.yaml"), calendar, lang).map((e) => ({ ...e, shown: d.name }));
      if (calendar !== undefined && !named.length) throw new Error(`${join(root, d.name, "calendar.yaml")}: its name can't be read`);
      return [
        ...packEntries(at(`text/${lang}.json`), json(join(root, d.name, "text", "en.json"))!, json(join(root, d.name, "text", `${lang}.json`))),
        ...named,
      ];
    });
}

/** Keycloak's theme jars in an unpacked release, checked against the version the appliance pins. */
async function keycloakJars(home: string, appliance: string): Promise<{ themes: JSZip; account: JSZip }> {
  const pinned = (json(join(appliance, "provision", "versions.json"))?.keycloak as { version?: string } | undefined)?.version;
  const lib = join(home, "lib", "lib", "main");
  const jar = async (name: string) => {
    const file = need("Keycloak", existsSync(lib) ? readdirSync(lib).find((f) => f.startsWith(`org.keycloak.keycloak-${name}-`) && f.endsWith(".jar")) : undefined,
                      join(lib, `org.keycloak.keycloak-${name}-<version>.jar`));
    const version = file.slice(`org.keycloak.keycloak-${name}-`.length, -".jar".length);
    if (pinned && version !== pinned) throw new Error(`Keycloak: ${home} is ${version}, the appliance pins ${pinned}`);
    return JSZip.loadAsync(readFileSync(join(lib, file)));
  };
  return { themes: await jar("themes"), account: await jar("account-ui") };
}

/** What the appliance's realm switches off: no page shows it (keycloak.json). */
const OFF = new RegExp(keycloakWords.switchedOff.pattern);
const switchedOff = (key: string) => keycloakWords.switchedOff.keys.includes(key) || OFF.test(key);

const inJar = async (jar: JSZip, path: string): Promise<string | undefined> => jar.file(path)?.async("string");

/** The keys the sign-in pages use: their templates, ours or else Keycloak's, and what they bring in; with the notices
 *  Keycloak puts on them (keycloak.json). */
async function loginKeys(themes: JSZip, appliance: string): Promise<string[]> {
  const { pages, notices } = keycloakWords.login;
  const keys: string[] = [];
  const seen = new Set<string>();
  const todo = [...pages];
  while (todo.length) {
    const name = todo.shift()!;
    if (seen.has(name)) continue;
    seen.add(name);
    const ftl = text(join(appliance, THEME, "login", name)) ?? await inJar(themes, `theme/keycloak.v2/login/${name}`)
      ?? await inJar(themes, `theme/base/login/${name}`);
    if (ftl === undefined) continue;  // a theme's own include (the logo): no words
    const found = templateKeys(ftl);
    todo.push(...found.uses);
    keys.push(...found.keys);
  }
  return [...new Set([...keys, ...notices])];
}

/** Every part's entries for `lang`, a shared sentence once, and how many each part gave. */
export async function readAll(folders: Folders, tables: Tables, lang: string): Promise<{ entries: Entry[]; parts: Parts }> {
  const { core, appliance } = folders;
  const parts: Parts = [];
  const all: Entry[] = [];
  const seen = new Set<string>();
  const add = (part: string, entries: Entry[]) => {
    const fresh = entries.filter((e) => {
      const id = `${e.file}#${JSON.stringify(e.path)}`;
      if (seen.has(id)) return false;
      seen.add(id);
      return true;
    });
    if (!fresh.length) throw new Error(`${part}: no sentences read`);
    parts.push([part, fresh.length]);
    all.push(...fresh);
  };
  const shared: Shared[] = [{ file: `core:packages/chat-ui/src/i18n/backups/${lang}.ts`, under: ["messages"], ...tables.backups }];

  add(`core's packs (${join(core, PLAYBOOKS)})`, packs("core", join(core, PLAYBOOKS), PLAYBOOKS, lang));
  add(`suveryn-packs (${folders.packs})`, packs("packs", folders.packs, "", lang));
  const gateway = join(core, GATEWAY);
  add("the gateway's words", jsonEntries("conversation", "gateway", `core:${GATEWAY}/${lang}.json`,
    need("the gateway's words", json(join(gateway, "en.json")), join(gateway, "en.json")), json(join(gateway, `${lang}.json`))));
  add("the chat", tableEntries("chat", `core:packages/chat-ui/src/i18n/${lang}.ts`, tables.chat.en, tables.chat.target, tables.chat.notes, shared));

  const { themes, account } = await keycloakJars(folders.keycloak, appliance);
  const theme = async (name: "login" | "account" | "email", chain: [JSZip, string][], keys: string[] | null, part: string) => {
    const ours = (l: string) => text(join(appliance, THEME, name, "messages", `messages_${l}.properties`));
    const kc = async (l: string) => (await Promise.all(chain.map(([jar, dir]) => inJar(jar, `${dir}/messages/messages_${l}.properties`))))
      .filter((t): t is string => t !== undefined);
    const en = need(part, ours("en"), join(appliance, THEME, name, "messages", "messages_en.properties"));
    add(part, keycloakEntries(name, `appliance:${THEME}/${name}/messages/messages_${lang}.properties`,
      { ours: { en, target: ours(lang) }, keycloak: { en: await kc("en"), target: await kc(lang) } }, keys, switchedOff));
  };
  await theme("login", [[themes, "theme/keycloak.v2/login"], [themes, "theme/base/login"]], await loginKeys(themes, appliance), "the sign-in pages");
  await theme("account", [[account, "theme/keycloak.v3/account"]], null, "the account console");
  await theme("email", [[themes, "theme/keycloak/email"], [themes, "theme/base/email"]], null, "the e-mails");

  add("the web setup", tableEntries("setup", `core:packages/chat-ui/src/setup/i18n/${lang}.ts`, tables.setup.en, tables.setup.target, tables.setup.notes, shared));
  const installer = join(appliance, INSTALLER);
  add("the installer", installerEntries(`appliance:${INSTALLER}/${lang}.json`,
    need("the installer", json(join(installer, "en.json")), join(installer, "en.json")), json(join(installer, `${lang}.json`))));
  return { entries: all, parts };
}
