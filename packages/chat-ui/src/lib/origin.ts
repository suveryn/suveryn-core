/**
 * A document's origin (docs/design/chat-ui.md §6; cases.md decision 7): where it comes from, as one
 * word and a detail, for the Documents overview's origin column and its filter, and the icon
 * that follows the document wherever it appears. The server decides what is a source (``source``);
 * this only says it.
 */
import type { Noticed, StoredDocument } from "../api";
import type { Messages } from "../i18n";
import { unlisted, worded } from "./listed";

/** source: the model may cite it; made: sūveryn's own output, never a source; pending: an upload that
 *  carries sūveryn's own export mark, waiting for a person to decide. */
export type OriginKind = "source" | "made" | "pending";

export function originKind(d: Pick<StoredDocument, "origin" | "source" | "provenance">): OriginKind {
  if ((d.origin ?? "uploaded") !== "uploaded") return "made";
  const p = d.provenance;
  if (p?.noticed && !p.confirmed) return "pending";
  return d.source === false ? "pending" : "source";
}

/** The kind of sūveryn output an upload looks like, as its sentences choose by it; one a newer server names: null. */
export function noticedKind(kind: string | null | undefined): Noticed["kind"] | null {
  return worded({ answer: "answer", playbook: "playbook" } satisfies Record<Noticed["kind"], Noticed["kind"]>, kind, null);
}

/** "This looks like an answer from sūveryn", or neutral words for a kind this version doesn't know (#159). */
export const noticedTitleOf = (kind: string | null | undefined, m: Messages): string => {
  const known = noticedKind(kind);
  return known ? m.noticedTitle({ kind: known }) : m.unknownValue;
};

/** What made a document sūveryn made, in words; one a newer server names: neutral words (#159). */
function madeBy(origin: StoredDocument["origin"], version: string | null | undefined, m: Messages): string {
  switch (origin) {
    case "playbook": return version ? m.originPlaybookVersion({ version }) : m.originPlaybook;
    case "answer": return m.originAnswerSaved;
    case "generated": return m.originExport;
    case "uploaded": return m.originUploaded;  // not made: originKind says so first
    default: return unlisted(origin, m.unknownValue);
  }
}

/** "Source · uploaded", "Made · playbook v1.0", "Made · answer, saved", "Source · uploaded, was an answer", "Waiting for your choice". */
export function originText(d: Pick<StoredDocument, "origin" | "source" | "provenance">, m: Messages): { word: string; detail: string } {
  const kind = originKind(d);
  const p = d.provenance;
  if (kind === "pending") return { word: m.originPending, detail: noticedTitleOf(p?.noticed?.kind ?? "answer", m) };
  if (kind === "made") {
    return { word: m.originMade, detail: madeBy(d.origin ?? "generated", p?.version, m) };
  }
  return { word: m.originSource, detail: p?.confirmed && p.noticed ? wasOutput(p.noticed.kind, m) : m.originUploaded };
}

function wasOutput(kind: string, m: Messages): string {
  const known = noticedKind(kind);
  return known ? m.originWasOutput({ kind: known }) : m.unknownValue;
}
