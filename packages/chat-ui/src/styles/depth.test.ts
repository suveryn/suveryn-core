/**
 * Depth comes from the brand's three levels (suveryn-brand's guidelines, "Depth" and "One look for every message";
 * suveryn-tracker#426). A shadow in a stylesheet is one of the levels, or a line drawn as a shadow (no blur: the focus
 * ring, a chosen card, a flagged citation, a badge's outline). The screenshots don't see a level that goes: a shadow
 * this soft stays under their threshold, so what has which level is held here.
 */
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const read = (file: string) => readFileSync(new URL(file, import.meta.url), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
const app = read("./app.css"), ui = read("../ui/ui.css");
const SHEETS = { "ui/ui.css": ui, "app.css": app, "setup/setup.css": read("../setup/setup.css"), "preview/preview.css": read("../preview/preview.css") };

const LEVEL = /^var\(--shadow-(raised|overlay|dialog)\)$/;
const RING = /^var\(--focus-ring(-inset|-gap)?\)$/;                     // defined in ui.css, checked there as lines
const LINE = /^(inset )?-?\d+(px)? -?\d+(px)? 0(px)?( \d+(\.\d+)?px)? (?!.*\d+px)\S.*$/;  // x, y, no blur, the spread, a colour

/** Every shadow that is neither a level nor a line. */
export function ownShadows(css: string): string[] {
  const values = [...css.matchAll(/(?:box-shadow|text-shadow|--focus-ring[\w-]*)\s*:([^;{}]*)/g)].map((m) => m[1].replace("!important", ""));
  const layers = values.flatMap((v) => v.split(/,(?![^(]*\))/)).map((s) => s.trim().replace(/\s+/g, " "));
  const drops = [...css.matchAll(/drop-shadow\(((?:[^()]|\((?:[^()]|\([^()]*\))*\))*)\)/g)].map((m) => m[1].trim());
  return [...layers.filter((s) => s !== "none" && !LEVEL.test(s) && !RING.test(s) && !LINE.test(s)), ...drops.filter((s) => !LINE.test(s))];
}

/** The declarations of the rule with exactly this selector. */
function rule(css: string, selector: string): string {
  const found = [...css.matchAll(/([^{}]+){([^{}]*)}/g)].filter((m) => m[1].trim() === selector).map((m) => m[2]);
  expect(found, selector).not.toEqual([]);
  return found.join(";");
}

describe("depth", () => {
  for (const [name, css] of Object.entries(SHEETS)) it(`${name} has no shadow of its own`, () => { expect(ownShadows(css)).toEqual([]); });

  it("tells a shadow of its own from a level and a line", () => {
    for (const own of ["0 8px 24px oklch(from var(--ink) l c h / 0.1)", "black 0 4px 12px", "0 4px var(--space-3) black", "var(--lift)",
                       "0 0 0 3px var(--glow), 0 1px 2px black", "0 0 .5em black"])
      expect(ownShadows(`.a { box-shadow: ${own}; }`), own).toHaveLength(1);
    for (const own of ["0 2px 4px black", "black 0 4px 12px"]) expect(ownShadows(`.a { filter: drop-shadow(${own}); }`), own).toHaveLength(1);
    expect(ownShadows(".a { box-shadow: inset 0 0 0 1.5px var(--text), var(--shadow-raised); filter: drop-shadow(1px 0 0 var(--b, var(--c))); }")).toEqual([]);
  });

  it("gives each thing its level", () => {
    for (const [css, selector, level] of [
      [app, ".composer", "raised"], [app, ".composer:has(textarea:focus)", "raised"], [app, ".fact-card.ui-card[data-compact]", "raised"],
      [ui, ".ui-popover", "overlay"], [ui, ".ui-chart-tip", "overlay"],
      [ui, ".ui-modal", "dialog"], [ui, ".ui-sheet", "dialog"], [ui, ".ui-drawer", "dialog"],
    ] as const) expect(rule(css, selector), selector).toMatch(new RegExp(`box-shadow:[^;]*var\\(--shadow-${level}\\)`));
  });

  it("a person's message is grey, flat and without a line, in a case as outside it", () => {
    expect(rule(app, ".bubble")).toMatch(/background: var\(--surface-alt\); border: 1px solid transparent/);
    expect(rule(app, ".bubble")).not.toMatch(/shadow/);
    expect([...app.matchAll(/([^{}]+){/g)].map((m) => m[1].trim()).filter((s) => /\.bubble\b/.test(s))).toEqual([".bubble"]);
  });

  it("what has no line of its own has a transparent one, which high-contrast colours draw", () => {
    for (const [css, selector] of [[app, ".bubble"], [ui, ".ui-modal"], [ui, ".ui-sheet"], [ui, ".ui-drawer"], [ui, '.ui-drawer[data-side="right"]']] as const)
      expect(rule(css, selector), selector).toMatch(/border(-top|-left|-right)?: 1px solid transparent/);
  });

  it("the page that says sūveryn didn't load carries shadow-raised (boot.js can't read the tokens)", () => {
    const plain = (s: string) => s.replace(/\d+\.\d+/g, (n) => String(Number(n)));  // 258.00 and 258 are one number
    const token = read("./tokens.css").match(/--shadow-raised:\s*([^;]+);/)![1];
    const boot = read("../../public/boot.js");
    expect([...boot.matchAll(/SHADOW_RAISED = "([^"]+)"/g)].map((m) => plain(m[1]))).toEqual([plain(token)]);
    expect(boot).toContain('box-shadow:" + SHADOW_RAISED');
    expect(boot.match(/box-shadow:/g)).toHaveLength(1);
  });
});
