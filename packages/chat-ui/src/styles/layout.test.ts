import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const css = readFileSync(new URL("./app.css", import.meta.url), "utf8");
const rule = (selector: string) => css.match(new RegExp(`^${selector.replace(".", "\\.")} \\{([^}]*)\\}`, "m"))?.[1] ?? "";

describe("layout (suveryn-tracker#23)", () => {
  it("only the conversation scrolls, never the page: one row as high as the window", () => {
    expect(rule(".app")).toMatch(/grid-template-rows:\s*minmax\(0,\s*1fr\)/);
    expect(rule(".app")).toMatch(/overflow:\s*hidden/);
    expect(rule(".main")).toMatch(/min-height:\s*0/);
    expect(rule(".conversation")).toMatch(/min-height:\s*0/);
    expect(rule(".conversation")).toMatch(/overflow-y:\s*auto/);
  });
});

describe("the line under a case (suveryn-tracker#365)", () => {
  it("is the group's 1 px line alone: a row under it draws none, and its dot is centred on that line", () => {
    expect(rule(".side-guide")).toMatch(/border-left:\s*1px solid/);
    expect(rule(".side-sub")).toMatch(/(?:^|[;{\s])border:\s*0;/);
    expect(css).not.toMatch(/\.side-sub[^{]*\{[^}]*border-(?:left|inline-start|inline)\b/);
    // the dot's centre: the row's edge, 4 px back for half its width, half a pixel more for the line's centre
    expect(rule(".side-dot")).toMatch(/width:\s*8px;[^}]*margin-left:\s*-4px[^;]*;[^}]*translateX\(-0\.5px\)/);
  });
});

describe("button rows (suveryn-tracker#364)", () => {
  it("a playbook's reply buttons wrap and sit 8 px apart, never touching", () => {
    expect(rule(".run-quick")).toMatch(/display:\s*flex/);
    expect(rule(".run-quick")).toMatch(/flex-wrap:\s*wrap/);
    expect(rule(".run-quick")).toMatch(/(?:^|[;{\s])gap:\s*var\(--space-2\)/);   // both ways, not a row-gap alone
    expect(css.match(/\.run-quick\b[^{]*\{/g)).toHaveLength(1);                        // and nothing overrides it
  });
});
