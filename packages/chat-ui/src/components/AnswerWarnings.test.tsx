/**
 * suveryn-tracker#157: an answer's warnings, one list from the server, drive both the lines under it and the marks in
 * it: a figure to check is marked, a marker whose source doesn't hold the claim is flagged, a calculation says why it
 * couldn't be made. Fictional answer; the sentences are the code's own words.
 */
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import en from "../i18n/en";
import type { AssistantTurn } from "../types";
import { AssistantMessage } from "./Messages";

// the remembered download format is the browser's: a server rendering has none to read
vi.mock("../lib/downloadFormat", async (real) => ({ ...(await real<object>()), useFormat: (kind: string) => (kind === "answer" ? "docx" : "xlsx") }));

const w = (code: string, params: Record<string, string | number>) => ({ kind: "warning" as const, code, params });
const TURN: AssistantTurn = {  // the figure is in no passage and source 2 doesn't hold it
  id: "c/2", role: "assistant", status: "done", grounded: true, model: "m",
  text: "De prijs is EUR 412.500,00 [1], met kosten 451.000,00 [2].",
  citations: [{ text: "De koopprijs bedraagt EUR 412.500,00.", source: { document_id: "d1", page: 2, location: "p. 2" } },
              { text: "De kosten zijn nog niet bekend.", source: { document_id: "d1", page: 3, location: "p. 3" } }],
  calculations: [{ expression: "1 / 0", result: null, error: "division by zero" }],
  supportSpans: [],
  warnings: [w("calc.division_by_zero", { calculation: 0 }), w("answer.figure_unverified", { figure: "451.000,00" }),
             w("answer.citation_mismatch", { marker: 1, source: 2, item: "451.000,00" })],
};
const shown = (turn: AssistantTurn) => renderToStaticMarkup(
  <AssistantMessage turn={turn} question="Wat kost het?" filenames={new Map([["d1", "akte.pdf"]])} onSource={() => undefined} />);

describe("an answer's warnings on the page", () => {
  it("mark the figure and the marker in the answer, and say each under it, from the one list", () => {
    const html = shown(TURN);
    expect(html).toMatch(/<mark class="unverified"[^>]*>451\.000,00<\/mark>/);  // the figure to check, marked in place
    expect(html.match(/cite-marker[^"]*flagged/g)).toHaveLength(1);              // only the second marker is flagged
    expect(html).toContain(en.messages["answer.figure_unverified"]({ figures: "451.000,00", count: 1 }).replaceAll("'", "&#x27;"));
    expect(html).toContain("Couldn&#x27;t calculate 1 / 0. It divides by zero.");
  });

  it("show nothing to check when there is nothing in the list", () => {
    const html = shown({ ...TURN, calculations: [], warnings: [] });
    expect(html).not.toContain('class="unverified"');
    expect(html).not.toMatch(/cite-marker[^"]*flagged/);
  });
});
