/**
 * A person's choice has its own marks (suveryn-brand guidelines, "The teal: a system status";
 * suveryn-tracker#286, #290): a choice of one shows the ink dot (Chosen), a choice of several a
 * ticked box, and a check on its own is only ever the system confirming something.
 */
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const read = (f: string) => readFileSync(new URL(f, import.meta.url), "utf8");
const css = read("./ui.css");
const singles = { "menus.tsx": read("./menus.tsx"), "lists.tsx": read("./lists.tsx") };

describe("choice marks", () => {
  it("the single-choice controls (Select, SelectField, the combobox, menus with a selection) never draw a check", () => {
    for (const [file, src] of Object.entries(singles)) {
      expect(src, file).not.toMatch(/import \{[^}]*\bCheck\b[^}]*\} from "lucide-react"/);
      expect(src, file).not.toMatch(/<Check\b/);
    }
  });

  it("every chosen option of a choice of one renders the dot", () => {
    const marks = Object.values(singles).flatMap((src) => [...src.matchAll(/(?:isSelected|selected) && <(\w+)/g)].map((m) => m[1]));
    expect(marks.length).toBeGreaterThanOrEqual(6);
    expect(new Set(marks)).toEqual(new Set(["Chosen"]));
  });

  it("the dot is ink, on the grid, and stays visible in forced colours", () => {
    expect(css).toMatch(/\.ui-chosen \{[^}]*width: 8px; height: 8px;[^}]*border-radius: 50%; background: var\(--text\);/);
    expect(css).toMatch(/@media \(forced-colors: active\) \{ \.ui-chosen \{ background: CanvasText;/);
  });

  it("a choice of several keeps its ticked box: the checkbox and the document picker", () => {
    expect(read("./choices.tsx")).toMatch(/<span className="ui-checkbox-box" aria-hidden><Check /);
    expect(read("./picker.tsx")).toMatch(/<span className="ui-pick-box"[^>]*>\{isSelected && <Check /);
  });
});
