/**
 * One sentence replaced in the text of the file it lives in (suveryn-tracker#148), everything else in the file left as
 * it is: a TypeScript table (found with vite's own parser, so no second one is added), a JSON text file, a Java
 * `.properties` file, a pack's calendar. What can't be found as a sentence written out in the file gives a reason.
 */
import { parseAst } from "vite";
import { propertyLines } from "./sources";

export type Edited = { text: string } | { refused: string };
const BY_HAND = "it isn't written out in its file: change it by hand";

type Ast = { type: string; start: number; end: number; value?: unknown; name?: string; [key: string]: unknown };
/** Where a sentence stands in a TypeScript table, and whether it is a message (`m("…")`). */
export type Spot = { start: number; end: number; message: boolean; value: string };

const bare = (n: Ast | null | undefined): Ast | undefined => {
  let node = n ?? undefined;
  while (node && /^TS(As|Satisfies|NonNull)Expression$/.test(node.type)) node = node.expression as Ast;
  return node;
};

/** Finds the sentences of a table's file by path: in the object it exports by default, or else its one exported object. */
export function spotsIn(source: string): (path: string[]) => Spot | undefined {
  const body = (parseAst(source, { lang: "ts" }) as unknown as { body: Ast[] }).body;
  const objects = new Map<string, Ast>();
  let main = "";
  const exported: string[] = [];
  for (const statement of body) {
    if (statement.type === "ExportDefaultDeclaration") main = (statement.declaration as Ast).name ?? "";
    const declared = statement.type === "ExportNamedDeclaration" ? statement.declaration as Ast | null : statement;
    if (declared?.type !== "VariableDeclaration") continue;
    for (const d of declared.declarations as Ast[]) {
      const init = bare(d.init as Ast);
      if (init?.type !== "ObjectExpression") continue;
      objects.set((d.id as Ast).name!, init);
      if (statement.type === "ExportNamedDeclaration") exported.push((d.id as Ast).name!);
    }
  }
  const root = objects.get(main || (exported.length === 1 ? exported[0] : ""));
  return (path) => spotAt(root, path);
}

function spotAt(root: Ast | undefined, path: string[]): Spot | undefined {
  let here = root;
  for (const part of path) {
    if (here?.type === "ObjectExpression") {
      const found: Ast | undefined = (here.properties as Ast[]).filter((p) => p.type === "Property" && ((p.key as Ast).name ?? (p.key as Ast).value) === part).at(-1);
      here = bare(found?.value as Ast);
    } else if (here?.type === "ArrayExpression") here = bare((here.elements as Ast[])[Number(part)]);
    else return undefined;
  }
  const message = here?.type === "CallExpression" && (here.callee as Ast).name === "m";
  const literal = message ? (here!.arguments as Ast[])[0] : here;
  return literal?.type === "Literal" && typeof literal.value === "string" ? { start: literal.start, end: literal.end, message, value: literal.value } : undefined;
}

function inTable(source: string, path: string[], sentence: string): Edited {
  const spot = spotsIn(source)(path);
  return spot ? { text: source.slice(0, spot.start) + JSON.stringify(sentence) + source.slice(spot.end) } : { refused: BY_HAND };
}

function inJson(source: string, path: string[], sentence: string): Edited {
  const all = JSON.parse(source);
  const holder = path.slice(0, -1).reduce((here, part) => here?.[part], all);
  if (!holder || typeof holder !== "object") return { refused: BY_HAND };
  holder[path.at(-1)!] = sentence;
  const indent = /^\{\r?\n([ \t]+)/.exec(source)?.[1] ?? 2;
  const text = JSON.stringify(all, null, indent) + (source.endsWith("\n") ? "\n" : "");
  return { text: source.includes("\r\n") ? text.replace(/\n/g, "\r\n") : text };
}

/** Over the words the theme takes from Keycloak and a reviewer corrected: a section's comment, as the others have. */
export const OWN_SECTION = "# ---- Keycloak's own words, as a native speaker corrected them";

function inProperties(source: string, key: string, sentence: string): Edited {
  const value = sentence.replace(/\\/g, "\\\\").replace(/\n/g, "\\n").replace(/\t/g, "\\t").replace(/^ /, "\\ ");
  const line = `${key.replace(/[\\:=\s#!]/g, (c) => `\\${c}`)}=${value}`;
  const found = propertyLines(source).find((p) => p.key === key);  // the first counts, as in the reading
  if (found) {
    const lines = source.split("\n");
    return { text: [...lines.slice(0, found.from), line, ...lines.slice(found.to + 1)].join("\n") };
  }
  const end = source === "" || source.endsWith("\n") ? source : `${source}\n`;
  const lastSection = end.split("\n").filter((l) => l.startsWith("# ----")).at(-1);
  return { text: `${end}${lastSection === OWN_SECTION ? "" : `${end ? "\n" : ""}${OWN_SECTION}\n`}${line}\n` };
}

function inCalendar(source: string, lang: string, sentence: string): Edited {
  const block = /^name:[ \t]*\r?\n((?:[ \t]+[\w-]+:.*\r?\n?)+)/m.exec(source);
  const line = block && new RegExp(`^([ \\t]+${lang}:[ \\t]*)(.*)$`, "m").exec(block[1]);
  if (!line) return { refused: BY_HAND };
  // YAML takes a plain sentence as it is; anything it could read as its own notation goes in quotes
  const plain = /^\p{L}[\p{L}\d ,.()'’-]*$/u.test(sentence) && !/^(y|n|yes|no|on|off|true|false|null)$/i.test(sentence);
  if (!plain && sentence.includes("'")) return { refused: BY_HAND };
  const at = block.index + block[0].length - block[1].length + line.index + line[1].length;
  return { text: source.slice(0, at) + (plain ? sentence : `'${sentence}'`) + source.slice(at + line[2].length) };
}

/** The file's text with the sentence at `path` replaced. */
export function edit(file: string, source: string, path: string[], sentence: string): Edited {
  if (file.endsWith(".ts")) return inTable(source, path, sentence);
  if (file.endsWith(".json")) return inJson(source, path, sentence);
  if (file.endsWith(".properties")) return inProperties(source, path[0], sentence);
  if (file.endsWith("calendar.yaml")) return inCalendar(source, path.at(-1)!, sentence);
  return { refused: BY_HAND };
}
