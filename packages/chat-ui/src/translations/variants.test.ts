import { describe, expect, it } from "vitest";
import { valuesOf, variants } from "./variants";

const rows = (vs: ReturnType<typeof variants>) =>
  vs.map((v) => [v.choices.map((c) => `${c.name}=${c.key}${c.numbers ? `(${c.numbers.join(",")})` : ""}`).join(" "), v.source, v.target]);

describe("a message as a reviewer reads it (suveryn-tracker#148)", () => {
  it("is one row when it has no variants, its values as [name] and its apostrophes single", () => {
    expect(variants("The backups'' status can''t be read. {why}", "De status van de back-ups is niet te lezen. {why}", "nl-BE"))
      .toEqual([{ choices: [], source: "The backups' status can't be read. [why]", target: "De status van de back-ups is niet te lezen. [why]" }]);
  });

  it("is a row per plural option, with the numbers each is shown for in the reviewed language", () => {
    const en = "{n, plural, one {# page} other {# pages}}";
    expect(rows(variants(en, "{n, plural, one {# pagina} other {# pagina''s}}", "nl-BE")))
      .toEqual([["n=one(1)", "[n] page", "[n] pagina"], ["n=other(2)", "[n] pages", "[n] pagina's"]]);
    // French "many" is shown by "other" when neither message has it: one row, both numbers named
    expect(rows(variants(en, "{n, plural, one {# page} other {# pages}}", "fr-BE")))
      .toEqual([["n=one(1)", "[n] page", "[n] page"], ["n=other(2,1000000)", "[n] pages", "[n] pages"]]);
    // and its own row when the translation has it
    expect(rows(variants(en, "{n, plural, one {# page} many {# de pages} other {# pages}}", "fr-BE")).map((r) => r[0]))
      .toEqual(["n=one(1)", "n=many(1000000)", "n=other(2)"]);
  });

  it("reads an option only the translation has: a French '=0'", () => {
    expect(rows(variants("{n, plural, other {# documents} one {# document}}", "{n, plural, =0 {1 document} one {# document} other {# documents}}", "fr-BE")))
      .toEqual([["n==0(0)", "[n] documents", "1 document"], ["n=one(1)", "[n] document", "[n] document"], ["n=other(2,1000000)", "[n] documents", "[n] documents"]]);
  });

  it("leaves out an option no number reaches, and names 'other' by a number no exact option takes", () => {
    const en = "{n, plural, =1 {one day} =2 {two days} other {# days}}";
    expect(rows(variants(en, "{n, plural, =1 {één dag} =2 {twee dagen} one {# dag} other {# dagen}}", "nl-BE")))
      .toEqual([["n==1(1)", "one day", "één dag"], ["n==2(2)", "two days", "twee dagen"], ["n=other(3)", "[n] days", "[n] dagen"]]);
    const twelve = `{n, plural, ${Array.from({ length: 12 }, (_, i) => `=${i + 1} {x}`).join(" ")} other {# days}}`;
    expect(rows(variants(twelve, undefined, "nl-BE")).at(-1)).toEqual(["n=other(13)", "[n] days", ""]);
    // French "one" holds 0 too: beside "=1" it is still shown, for 0
    expect(rows(variants("{n, plural, =1 {a} one {b} other {c}}", undefined, "fr-BE")).map((r) => r[0])).toEqual(["n==1(1)", "n=one(0)", "n=other(2,1000000)"]);
  });

  it("follows a plural inside a choice, path by path, with a choice only the translation has", () => {
    const en = "{given, select, true {{count, plural, one {Given: {documents}. Use it.} other {Given: {documents}. Use one.}}} other {Nothing yet.}}";
    expect(rows(variants(en, undefined, "nl-BE"))).toEqual([
      ["given=true count=one(1)", "Given: [documents]. Use it.", ""],
      ["given=true count=other(2)", "Given: [documents]. Use one.", ""],
      ["given=other", "Nothing yet.", ""],
    ]);
    expect(rows(variants("{role, select, reader {Reads} other {Works}}", "{role, select, reader {Leest} manager {Beheert} other {Werkt}}", "nl-BE")))
      .toEqual([["role=reader", "Reads", "Leest"], ["role=manager", "Works", "Beheert"], ["role=other", "Works", "Werkt"]]);
  });

  it("gives a text that isn't a message as it is, and a sentence only the translation has by its own options", () => {
    expect(variants("Broken {", "Kapot {", "nl-BE")).toEqual([{ choices: [], source: "Broken {", target: "Kapot {" }]);
    expect(rows(variants("", "{n, plural, one {# dag} other {# dagen}}", "nl-BE"))).toEqual([["n=one(1)", "", "[n] dag"], ["n=other(2)", "", "[n] dagen"]]);
    expect(variants("", "Alleen hier.", "nl-BE")).toEqual([{ choices: [], source: "", target: "Alleen hier." }]);
  });

  it("names a message's values, for their notes", () => {
    expect(valuesOf("{who} gave {n, plural, one {# file} other {# files}}: {why}")).toEqual(["who", "n", "why"]);
    expect(valuesOf("Broken {")).toEqual([]);
  });
});
