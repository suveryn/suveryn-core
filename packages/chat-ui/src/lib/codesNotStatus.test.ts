/**
 * suveryn-tracker#156: a screen decides what to say or do by a message's code and kind, never by the HTTP status it came
 * with (the decision of 12 November 2026, *Messages are codes*). This reads every screen's and library's code (not its
 * comments) for a comparison of a status with a number.
 *
 * Not read, by name: the code that calls the gateway (`api.ts`, and the web setup's `setup/api.ts`): the transport,
 * where a status is what it is about (401 signs the person out, 429 slows down, 2xx is an answer, 503 is /health's
 * answer while the model loads), and which turns everything else into a message (`problemOf`); the generated client;
 * tests; the screen previews' sample server. Two lines elsewhere, named below: the registry's own table of the code a
 * status stands for (`generalMessage`), and the clock's check that an answer is one at all (2xx) before it measures.
 */
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { failureOf, noticeOf } from "./messages";
import { Unreachable } from "./gateway";

const SRC = new URL("..", import.meta.url).pathname;
const TRANSPORT = new Set(["api.ts", "setup/api.ts"]);
const NOT_READ = /^(generated|preview|test)\/|\.test\.tsx?$/;
const NAMED = [/^lib\/messages\.ts:\d+: const code = general\.statuses\[String\(status\)\]/,
               /^lib\/clock\.ts:\d+: if \(answer\.status < 200 \|\| answer\.status >= 300\) return null;/];
// comments blanked, their lines kept, so a finding names its true line
const withoutComments = (code: string) => code.replace(/\/\*[\s\S]*?\*\//g, (c) => c.replace(/[^\n]/g, " ")).replace(/(^|[^:])\/\/.*$/gm, "$1");
const BY_STATUS = new RegExp([
  /\bstatus\s*(?:===?|!==?|>=?|<=?)\s*[1-5]\d\d\b/,           // e.status === 409
  /\b[1-5]\d\d\s*(?:===?|!==?)\s*[\w.]*status\b/,              // 409 === e.status
  /\[[\d\s,]*[1-5]\d\d[\d\s,]*\]\.includes\((?:[^()]|\([^()]*\))*status\)/,  // [404, 409].includes(e.status), ((e as HttpError).status)
  /\bcase\s+[1-5]\d\d\s*:/,                                     // switch (e.status) { case 409: }
].map((r) => r.source).join("|"));

describe("a screen acts on the code and its kind, never on the status", () => {
  it("no screen or library compares a status with a number, but the transport", () => {
    const files = (readdirSync(SRC, { recursive: true }) as string[])
      .filter((f) => /\.tsx?$/.test(f) && !TRANSPORT.has(f) && !NOT_READ.test(f));
    expect(files.length).toBeGreaterThan(100);
    const found = files.flatMap((f) => withoutComments(readFileSync(join(SRC, f), "utf8")).split("\n")
      .flatMap((line, i) => (BY_STATUS.test(line) ? [`${f}:${i + 1}: ${line.trim()}`] : [])));
    expect(found.filter((x) => !NAMED.some((n) => n.test(x)))).toEqual([]);
    expect(NAMED.every((n) => found.some((x) => n.test(x)))).toBe(true);  // a named line that went away goes from the list
  });

  it("which the test itself finds", () => {
    expect(BY_STATUS.test("if (e instanceof HttpError && e.status === 409) {")).toBe(true);
    expect(BY_STATUS.test("const unreachable = e.status >= 500;")).toBe(true);
    expect(BY_STATUS.test("if ([404, 409].includes(e.status)) return;")).toBe(true);
    expect(BY_STATUS.test("  case 409: return m.taken;")).toBe(true);
    expect(BY_STATUS.test("if ([409].includes((e as HttpError).status)) return;")).toBe(true);
    expect(withoutComments("/* one\n two */\nx").split("\n")).toHaveLength(3);  // lines kept
    expect(BY_STATUS.test("if (failureOf(e).code === \"case.reference_exists\") {")).toBe(false);
  });
});

describe("the kind and the registry's retry decide how a notice reads (the founder's \"Icon + ink, calm when down\")", () => {
  it("a part that is down is calm, with Try again where retrying can help", () => {
    expect(noticeOf({ kind: "unavailable", code: "conversation.unavailable" })).toEqual({ tone: "note", icon: "down", retry: true });
  });

  it("a refusal is full ink, with no Try again unless the registry says so", () => {
    expect(noticeOf({ kind: "refused", code: "account.email_exists" })).toEqual({ tone: "error", icon: "alert", retry: false });
    expect(noticeOf({ kind: "refused", code: "request.too_many" })).toEqual({ tone: "error", icon: "alert", retry: true });
  });

  it("something nobody planned for is full ink; a warning has its triangle and nothing to try again", () => {
    expect(noticeOf({ kind: "internal", code: "system.internal" })).toEqual({ tone: "error", icon: "alert", retry: true });
    expect(noticeOf({ kind: "warning", code: "answer.figure_unverified" })).toEqual({ tone: "error", icon: "warning", retry: false });
  });

  it("reads the message a failure carries, through words a screen put around it", () => {
    const refused = Object.assign(new Error("Er bestaat al een account."), { problem: { kind: "refused", code: "account.email_exists" } });
    expect(failureOf(new Error("Niet opgeslagen: …", { cause: refused })).code).toBe("account.email_exists");
    expect(failureOf(new Unreachable("De server is niet bereikbaar.")).kind).toBe("unavailable");
    expect(failureOf("Vul een naam in.").kind).toBe("refused");
    expect(failureOf(new Error("boom")).kind).toBe("internal");
  });
});
