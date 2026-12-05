/**
 * suveryn-tracker#156, the founder's "Icon + ink, calm when down": a failure's notice reads by what the person can do,
 * from the message it carries; the brand has no red and no yellow, so the icon and full or dimmed ink carry it. Try again
 * is offered where the screen has something to try again and the registry says it can help. Fictional failures.
 */
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import en from "../i18n/en";
import { vi } from "vitest";
import type { AssistantTurn } from "../types";
import { dialogFailure, FailureNotice, failureTextBesideRetry, said } from "./FailureNotice";
import { AssistantMessage } from "./Messages";

// the remembered download format is the browser's: a server rendering has none to read
vi.mock("../lib/downloadFormat", async (real) => ({ ...(await real<object>()), useFormat: (kind: string) => (kind === "answer" ? "docx" : "xlsx") }));

const failure = (kind: string, code: string, words: string) => Object.assign(new Error(words), { problem: { kind, code, params: {} } });
const shown = (f: unknown, onRetry?: () => void) => renderToStaticMarkup(<FailureNotice failure={f} onRetry={onRetry} />);

describe("a failure's notice", () => {
  it("beside Try again the sentence leaves trying again to the link; without one it says it (suveryn-tracker#312)", () => {
    const down = failure("unavailable", "system.database_unavailable", en.messages["system.database_unavailable"]);
    const withLink = shown(down, () => undefined);
    expect(withLink).toContain("The database isn&#x27;t answering.");
    expect(withLink).not.toContain("Try again in a minute");
    expect(withLink).toContain(en.tryAgain);
    expect(shown(down)).toContain("The database isn&#x27;t answering. Try again in a minute.");
    // a screen's own sentence around the code's words
    const around = renderToStaticMarkup(<FailureNotice failure={down} onRetry={() => undefined}>{en.usageUnavailable({ why: down.message })}</FailureNotice>);
    expect(around).toContain("Usage can&#x27;t be shown right now. The database isn&#x27;t answering.");
    expect(around).not.toContain("Try again in a minute");
  });

  it("a part that is down is calm, says so, and offers Try again", () => {
    const html = shown(failure("unavailable", "conversation.unavailable", "Conversations can't be saved right now."), () => undefined);
    expect(html).toContain('data-tone="note"');
    expect(html).toContain('role="status"');
    expect(html).toContain("lucide-cloud-off");
    expect(html).toContain(en.tryAgain);
  });

  it("a refusal is in full ink, an alert, and offers nothing to try again", () => {
    const html = shown(failure("refused", "account.email_exists", "An account with this e-mail address exists."), () => undefined);
    expect(html).toContain('data-tone="error"');
    expect(html).toContain('role="alert"');
    expect(html).toContain("lucide-circle-alert");
    expect(html).not.toContain(en.tryAgain);
  });

  it("offers Try again only where the screen has something to try again", () => {
    expect(shown(failure("unavailable", "conversation.unavailable", "Down."))).not.toContain(en.tryAgain);
  });

  it("keeps a screen's words around a failure, and reads by what it carries", () => {
    const html = shown(said(failure("unavailable", "backup.unavailable", "down"), "The backups can't be read now."), () => undefined);
    expect(html).toContain("The backups can&#x27;t be read now.");
    expect(html).toContain('data-tone="note"');
  });

  it("gives a dialog the same: its words, its tone and its icon", () => {
    const d = dialogFailure(failure("refused", "case.reference_exists", "Taken."));
    expect([d.error, d.errorTone]).toEqual(["Taken.", "error"]);
    expect(dialogFailure(null).error).toBeUndefined();
  });
});

describe("a failed answer reads by its message too", () => {
  it("a model that is down is calm; something nobody planned for is in full ink", async () => {
    const { AssistantMessage } = await import("./Messages");
    const turn = (failure: { kind: string; code: string }) => renderToStaticMarkup(
      <AssistantMessage turn={{ id: "c/2", role: "assistant", text: "", citations: [], grounded: false, status: "error",
                                failure: { ...failure, params: {} } }} question="Wat kost het?" filenames={new Map()} onSource={() => undefined} />);
    expect(turn({ kind: "unavailable", code: "model.unavailable" })).toMatch(/class="answer-failed" data-tone="note"/);
    expect(turn({ kind: "internal", code: "system.internal" })).toMatch(/class="answer-failed" data-tone="error"/);
  });
});

describe("a failed answer beside Regenerate (suveryn-tracker#312)", () => {
  const turn = (over: Partial<AssistantTurn>): AssistantTurn => ({ id: "c/2", role: "assistant", status: "error", grounded: true, model: "m", text: "",
    citations: [], calculations: [], supportSpans: [], warnings: [], ...over });
  const down = { kind: "unavailable", code: "model.unavailable", params: {} };
  const answer = (t: AssistantTurn, regenerate: boolean) => renderToStaticMarkup(
    <AssistantMessage turn={t} question="What does it cost?" filenames={new Map()} onSource={() => undefined} onRegenerate={regenerate ? () => undefined : null} />);
  it("leaves trying again to the button; without the button the sentence says it", () => {
    const failed = turn({ error: en.messages["model.unavailable"], failure: down });
    expect(answer(failed, true)).toContain("The answer failed. The model isn&#x27;t available right now.");
    expect(answer(failed, true)).not.toContain("Try again in a moment");
    expect(answer(failed, false)).toContain("Try again in a moment");
  });
  it("an answer that failed without a message doesn't say Ask again", () => {
    expect(answer(turn({}), true)).toContain("The answer failed.");
    expect(answer(turn({}), true)).not.toContain("Ask again");
  });
});

describe("a page that couldn't load, with its Try again button (Users)", () => {
  it("says the failure without try again", () => {
    const down = failure("unavailable", "auth.unavailable", en.messages["auth.unavailable"]);
    expect(failureTextBesideRetry(down, en)).toBe("Sign-in isn't working.");
  });
});
