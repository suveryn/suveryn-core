/**
 * The screen previews (README, "Screen previews") are for development: never a build input, and each
 * one names its design board.
 */
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import * as sample from "./sample";

const ROOT = new URL("../..", import.meta.url);

describe("screen previews", () => {
  it("are not shipped: preview.html is not a build input", () => {
    const config = readFileSync(new URL("vite.config.ts", ROOT), "utf8");
    const input = config.match(/input:\s*\{([^}]*)\}/)?.[1] ?? "";
    expect(input).toContain("index.html");
    expect(input).not.toContain("preview");
  });

  it("each preview has a unique id and names a design board", () => {
    const source = readFileSync(new URL("src/preview/previews.tsx", ROOT), "utf8");
    const entries = [...source.matchAll(/\{ id: "([a-z0-9-]+)", board: "([A-Z]\d{2})"/g)];
    expect(entries.length).toBeGreaterThan(0);
    const ids = entries.map((e) => e[1]);
    expect(new Set(ids).size).toBe(ids.length);
  });
});

describe("the sample playbook runs", () => {
  // suveryn-tracker#333's p01-suggested waited at a step the sample deed intake didn't have: its turn was drawn empty,
  // without the buttons it was made to show, and its baseline was taken so. Every step a sample run is at, or speaks
  // at, is one of the sample playbook's, and a request it asks has its words.
  const runs = Object.entries(sample).flatMap(([name, value]) => (Array.isArray(value) ? value : [])
    .filter((route): route is [string, RegExp, { turns: unknown[] }] =>
      Array.isArray(route) && route[1] instanceof RegExp && route[1].source.includes("runs\\/run-124")
      && Array.isArray((route[2] as { turns?: unknown })?.turns))
    .map(([, , run]) => [name, run] as const));
  const all = [["RUN", sample.RUN] as const, ...runs];
  const steps = new Map(sample.DEED_INTAKE.steps.map((s) => [s.id, s.kind]));

  it.each(all)("%s is at, and speaks at, the sample playbook's own steps", (_, run) => {
    const r = run as typeof sample.RUN;
    if (r.step) {
      expect(steps.has(r.step), r.step).toBe(true);
      // the screen trusts the run's kind of step before the playbook's: the buttons and the header word follow it
      expect(r.step_kind, `${r.step}'s kind`).toBe(steps.get(r.step));
    }
    for (const turn of r.turns.filter((t) => t.role === "playbook" && t.step_id)) {
      expect(steps.has(turn.step_id!), turn.step_id!).toBe(true);
      if (turn.meta.kind === "request") {
        expect(steps.get(turn.step_id!), turn.step_id!).toBe("request");
        expect(sample.DEED_INTAKE.text.nl.questions[turn.step_id!], turn.step_id!).toBeTruthy();
      }
    }
  });

  it("finds the runs it checks", () => {
    expect(all.map(([name]) => name)).toContain("RUN_SUGGESTING");
  });
});
