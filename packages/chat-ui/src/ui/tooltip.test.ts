// A row's tooltip shows only while its text is cut off (suveryn-tracker#332): a title that fits is on the screen
// already, and its tooltip would only cover the row above.
import { describe, expect, it } from "vitest";
import { isCutOff, mayOpen } from "./tooltip";

const text = (scrollWidth: number, clientWidth: number) => ({ current: { scrollWidth, clientWidth } as HTMLElement });

describe("a tooltip", () => {
  it("of a control opens as before", () => {
    expect(mayOpen(undefined)).toBe(true);
  });

  it("of a row opens only while the row's text is cut off", () => {
    expect(mayOpen(text(240, 180))).toBe(true);
    expect(mayOpen(text(120, 180))).toBe(false);
    expect(mayOpen(text(180, 180))).toBe(false);
    expect(mayOpen({ current: null })).toBe(false);  // not on the screen: nothing cut off
  });

  it("reads cut off as wider than its room", () => {
    expect(isCutOff(text(181, 180).current)).toBe(true);
    expect(isCutOff(text(180, 180).current)).toBe(false);
    expect(isCutOff(null)).toBe(false);
  });
});
