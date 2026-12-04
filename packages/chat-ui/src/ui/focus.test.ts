/**
 * One focus look on every control (docs/design/chat-ui.md, "Focus looks the same on every control"): a field
 * that frames a text box (the kit's search field, the composer) draws it on its own border, and the box inside
 * draws none, though the page-wide `:focus-visible` (styles/app.css) would ring it (suveryn-tracker#305).
 */
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const ui = readFileSync(new URL("./ui.css", import.meta.url), "utf8");
const app = readFileSync(new URL("../styles/app.css", import.meta.url), "utf8");
const field = "border-color: var(--focus-border); box-shadow: 0 0 0 3px var(--focus-glow);";

describe("a framed field has one focus ring", () => {
  it("the page-wide ring this guards against is still there", () => {
    expect(app).toMatch(/^:focus-visible \{[^}]*box-shadow: var\(--focus-ring\)/m);
  });

  it("the search field rings as a whole, from :focus-within (React Aria's SearchField sets no data-focus-within)", () => {
    expect(ui).toContain(`.ui-search:focus-within { ${field} }`);
    expect(ui).not.toMatch(/\.ui-search\[data-focus-within\]/);
    expect(ui).toMatch(/\.ui-search-input:focus-visible \{ box-shadow: none; \}/);
  });

  it("the composer rings on its own border, its question box doesn't", () => {
    expect(app).toContain(`.composer:focus-within { ${field} }`);
    expect(app).toMatch(/\.composer textarea:focus-visible \{ box-shadow: none; \}/);
  });
});
