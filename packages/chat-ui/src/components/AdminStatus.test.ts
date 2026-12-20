/** Status's clock row and the line under it agree (VM regression 03c8f74, finding 6). */
import { describe, expect, it } from "vitest";
import type { StatusCheck } from "../api";
import en from "../i18n/en";
import { detail, thisPcOff } from "./AdminStatus";

describe("the clock row", () => {
  const row = { id: "clock", ok: true, synced: false } as StatusCheck;
  it("says what this PC measured while the browsers' earlier reports still say on time", () => {
    expect(thisPcOff(row, { offset_ms: -95_000, rtt_ms: 4 })).toBe(-95_000);
    expect(thisPcOff(row, { offset_ms: 2_000, rtt_ms: 4 })).toBeNull();          // on time here too
    expect(thisPcOff({ ...row, synced: true }, { offset_ms: -95_000, rtt_ms: 4 })).toBeNull();  // a time server keeps it
    expect(thisPcOff({ ...row, ok: false }, { offset_ms: -95_000, rtt_ms: 4 })).toBeNull();    // the row says it already
    expect(thisPcOff(row, null)).toBeNull();
  });
});

describe("the answering row's prompt cache (suveryn-tracker#397)", () => {
  const row = (extra: Partial<StatusCheck>) => ({ id: "answering", ok: true, ...extra }) as StatusCheck;
  it("gives its size, says when it is off and why that matters, and says nothing when the server doesn't", () => {
    expect(detail(row({ in_progress: 2, cache_mib: 18432 }), en)).toBe("2 in progress · Prompt cache up to 19 GB");
    expect(detail(row({ in_progress: 0, cache_mib: 0 }), en))
      .toBe("Prompt cache off. The appliance has too little memory for it, so a long question asked again takes longer.");
    expect(detail(row({ in_progress: 1, cache_mib: null }), en)).toBe("1 in progress");
    expect(detail(row({ in_progress: 0 }), en)).toBe("");
  });
});

