/**
 * suveryn-tracker#156, the founder's "Icon + ink, calm when down": a failure's notice reads by what the person can do,
 * from the message it carries; the brand has no red and no yellow, so the icon and full or dimmed ink carry it. Try again
 * is offered where the screen has something to try again and the registry says it can help. Fictional failures.
 */
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import en from "../i18n/en";
import { dialogFailure, FailureNotice, said } from "./FailureNotice";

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
