/**
 * suveryn-tracker#159, the founder's "Grey line": a turn this version can't read stays in its place as a quiet line that
 * says so, never "The answer failed", never its unchecked words, no Regenerate; a question keeps its words and says that
 * part of it can't be shown. Fictional turns.
 */
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import en from "../i18n/en";
import type { AssistantTurn, UserTurn } from "../types";
import { AssistantMessage, UserMessage } from "./Messages";

vi.mock("../lib/downloadFormat", async (real) => ({ ...(await real<object>()), useFormat: (kind: string) => (kind === "answer" ? "docx" : "xlsx") }));

const escaped = (text: string) => text.replaceAll("'", "&#x27;");

describe("a turn this version can't read, on the page", () => {
  it("is a quiet line saying a message can't be shown: not a failure, nothing to regenerate", () => {
    const turn: AssistantTurn = { id: "c/2", role: "assistant", text: "", citations: [], grounded: false, status: "unreadable" };
    const html = renderToStaticMarkup(<AssistantMessage turn={turn} question="Wat kost het?" filenames={new Map()} onSource={() => undefined}
                                                       onRegenerate={() => undefined} />);
    expect(html).toContain(escaped(en.messageUnreadable));
    expect(html).not.toContain(escaped(en.answerFailedPlain));
    expect(html).not.toContain("answer-failed");
    expect(html).not.toContain(escaped(en.regenerate));
  });

  it("keeps a question's words, and says part of it can't be shown", () => {
    const turn: UserTurn = { id: "c/1", role: "user", text: "Wat is de koopprijs?", attachments: [], unreadable: true };
    const html = renderToStaticMarkup(<UserMessage turn={turn} />);
    expect(html).toContain("Wat is de koopprijs?");
    expect(html).toContain(escaped(en.messagePartUnreadable));
  });
});
