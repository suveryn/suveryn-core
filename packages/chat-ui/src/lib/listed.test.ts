/** suveryn-tracker#159: a value of a fixed list the page doesn't know shows neutral words, never its raw word. */
import { describe, expect, it } from "vitest";
import { unlisted, worded } from "./listed";

describe("a value of a fixed list, in words", () => {
  const words = { open: "Open", closed: "Closed" } as const;

  it("is its words when the page knows it", () => {
    expect(worded(words, "closed", "Not known to this version")).toBe("Closed");
  });

  it("is the neutral words for a value the page doesn't know, or none, never the raw word", () => {
    expect(worded(words, "archived", "Not known to this version")).toBe("Not known to this version");
    expect(worded(words, null, "—")).toBe("—");
    expect(worded(words, "toString", "?")).toBe("?");  // a name every object has isn't a word of the list
  });

  it("ends a switch: what a newer server sends gets the neutral words", () => {
    const say = (state: "open" | "closed") => {
      switch (state) {
        case "open": return "Open";
        case "closed": return "Closed";
        default: return unlisted(state, "Not known to this version");
      }
    };
    expect(say("archived" as "open")).toBe("Not known to this version");
  });
});
