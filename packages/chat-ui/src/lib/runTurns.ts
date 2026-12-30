/**
 * A playbook run's thread in the reader's language. The server stores a playbook's own turn as its meaning only (its
 * kind and facts, never a sentence), and a person's button or form answer as the values given; this module words both
 * (decision of 12 November 2026, *Meaning on the server, words at the edge*). The kinds are the server's
 * `turn_kinds.json`, which this module's test reads, so a kind the screen can't word fails. A turn stored before the
 * decision has its text, shown as it is.
 */
import type { Messages } from "../i18n";
import type { RunTurn } from "../api";
import { factLabel, optionLabel, type PlaybookWords } from "./playbooks";
import { unlisted } from "./listed";

/** A playbook turn's meaning (`meta`), as the server writes it. */
export type TurnMeta = RunTurn["meta"];

/** The kinds a run's line in the middle shows (who did what, when), not the playbook speaking. */
export const EVENTS = new Set<string>(["paused", "resumed", "stopped", "cancelled", "confirmed"] satisfies NonNullable<TurnMeta["kind"]>[]);

/** What the playbook says in a turn, in the reader's language; the checkpoint's line when no review shows under it. */
export function playbookTurnText(meta: TurnMeta, m: Messages, words: PlaybookWords): string {
  const label = (id: string) => factLabel(words, id);
  const step = (id: string | null | undefined) => words.steps?.[id ?? ""] ?? id ?? "";
  switch (meta.kind) {
    case "request": return words.questions?.[meta.step ?? ""] ?? "";
    case "ask": {
      const list = (meta.facts ?? []).map(label).join(", ");
      // asked again: a choice that decides which steps run can't stay open (suveryn-tracker#413)
      if (meta.needed) return m.runAskNeeded({ list });
      // a person's to give: no read looked for these facts, so the documents aren't said to lack them. The pack's
      // question when it is a sentence of its own; a template with {label} is written for facts the documents lacked
      if (meta.given) {
        const question = words.questions?.[meta.step ?? ""];
        return question && !question.includes("{label}") ? question : m.runAskGiven({ list });
      }
      return m.runAskTurn({ found: meta.found ?? 0, total: meta.total ?? 0, list });
    }
    case "skipped_step": return meta.value
      ? m.runStepNotNeeded({ step: step(meta.step), fact: label(meta.fact ?? ""), option: optionLabel(words, meta.fact ?? "", meta.value) })
      : m.runStepUnknown({ step: step(meta.step), fact: label(meta.fact ?? "") });
    case "checkpoint": return m.pbReviewIntroNone({ found: meta.found ?? 0, total: meta.total ?? 0 });
    case "changed": return m.runChanged({ label: label(meta.fact ?? ""), value: optionLabel(words, meta.fact ?? "", meta.value ?? "") });
    // the option a person's words were read as: nothing can check that against them, so it is shown (suveryn-tracker#439)
    case "placed": return m.runPlaced({ label: label(meta.fact ?? ""), value: optionLabel(words, meta.fact ?? "", meta.value ?? "") });
    // a value that isn't all in the person's words is never stored; at the checkpoint the fact has a field too
    case "unplaced": {
      const list = (meta.refused ?? []).map(label).join(", ");
      if (list) return meta.facts ? m.runRefusedAsk({ list }) : m.runRefusedChange({ list });
      return meta.facts ? m.runUnplacedAsk : m.runUnplacedChange;
    }
    case "already_unknown": return m.runAlreadyUnknown({ facts: (meta.facts ?? []).map(label).join(", ") });
    case "read_in_part": return m.runReadInPart({ documents: (meta.documents ?? []).join(", ") });
    case "nothing_given": {  // a document deleted since has no name left: not named, as it has no button
      const named = (meta.attachments ?? []).map((a) => a.filename).filter(Boolean);
      return m.runNothingGiven({ step: step(meta.step), given: named.length > 0, count: named.length, documents: named.join(", ") });
    }
    case "late_documents": return m.runLateDocuments({ documents: (meta.documents ?? []).join(", "), step: step(meta.step), count: (meta.documents ?? []).length, again: (meta.reads ?? []).length > 0 });
    // an event's line, said by ``eventText``; a person's turn has no kind
    case "paused": case "resumed": case "stopped": case "cancelled": case "confirmed": case null: case undefined: return "";
    default: return unlisted(meta.kind, m.runTurnUnknown);  // a newer server's kind: neutral words (#159)
  }
}

/** An event's line: who paused, resumed, stopped, cancelled or confirmed the run, and when. */
export function eventText(meta: TurnMeta, who: string, at: string, m: Messages): string {
  switch (meta.kind) {
    case "confirmed": return m.runConfirmedLine({ name: who, time: at });
    case "paused": return m.runPausedLine({ name: who, time: at });
    case "resumed": return m.runResumedLine({ name: who, time: at });
    case "stopped": return m.runStoppedLine({ name: who, time: at });
    case "cancelled": return meta.reason ? m.runCancelledLineReason({ name: who, time: at, reason: meta.reason }) : m.runCancelledLine({ name: who, time: at });
    default: return m.runEventUnknownLine({ name: who, time: at });  // never another event's words (#159)
  }
}

/** A person's turn: what they wrote, or else what their button or form said, in the reader's language. */
export function personTurnText(turn: Pick<RunTurn, "text" | "meta">, m: Messages, words: PlaybookWords): string {
  if (turn.text) return turn.text;
  const { meta } = turn;
  if (meta.none) return m.runNoDocument;
  if (meta.case_documents) return m.runUseCaseDocuments;
  if (meta.unknown) return m.answerPlaceholder;
  const given = Object.entries(meta.answers ?? {}).filter(([, v]) => v.trim());
  return given.length ? given.map(([f, v]) => `${factLabel(words, f)}: ${optionLabel(words, f, v)}`).join("\n")
    : meta.answers ? m.answerPlaceholder : "";
}
