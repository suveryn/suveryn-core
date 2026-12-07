// @vitest-environment node
/**
 * A file in a question box or a sent turn is drawn in one place, `Chips.tsx` (suveryn-tracker#330): the playbook's
 * question box had its own copy, every improvement went to the other one, and it dropped a file it couldn't read
 * without a word. A screen draws files with `UploadCards` (a question box) or `SentFiles` (a sent turn); this test
 * fails when a component draws a file's card or chip itself again.
 */
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { describe, expect, it } from "vitest";

const SRC = join(__dirname, "..");
const files = (dir: string): string[] => readdirSync(dir).flatMap((n) => {
  const p = join(dir, n);
  return statSync(p).isDirectory() ? files(p) : p.endsWith(".tsx") && !/\.test\.tsx$/.test(p) ? [p] : [];
});
/** What only Chips.tsx may draw: a file's card or chip, their lists, and the line under sent files. */
const DRAWN_ONLY_THERE = [/className="[^"]*\b(card-attachment|chip-attachment|attachment-cards|attachment-note)\b/, /<(AttachmentCard|AttachmentChip)\b/];
/** Where a file may be drawn outside: the previews draw sample turns through the same pieces. */
const ALLOWED = new Set(["components/Chips.tsx"]);

describe("a file is drawn in one place", () => {
  it("only Chips.tsx draws a file's card or chip; the screens use UploadCards and SentFiles", () => {
    const outside = files(SRC).map((p) => relative(SRC, p).replaceAll("\\", "/"))
      .filter((p) => !ALLOWED.has(p) && !p.startsWith("preview/"))
      .filter((p) => DRAWN_ONLY_THERE.some((re) => re.test(readFileSync(join(SRC, p), "utf8"))));
    expect(outside).toEqual([]);
  });

  it("both question boxes draw their files with UploadCards, and both sent turns with SentFiles", () => {
    const read = (p: string) => readFileSync(join(SRC, p), "utf8");
    expect(read("components/Composer.tsx")).toMatch(/<UploadCards\b/);
    expect(read("components/RunConversation.tsx")).toMatch(/<UploadCards\b/);
    expect(read("components/Messages.tsx")).toMatch(/<SentFiles\b/);
    expect(read("components/RunConversation.tsx")).toMatch(/<SentFiles\b/);
    expect(read("components/RunConversation.tsx")).not.toMatch(/\buploadDocument\(/);   // the box's own upload copy is gone
  });
});
