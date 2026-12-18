import { describe, expect, test } from "bun:test";
import {
  DEFAULT_PROOFREAD_FORM,
  DEFAULT_PROOFREAD_INSTRUCTIONS,
  MAX_PROOFREAD_INSTRUCTIONS,
  parseProofreadLog,
  proofreadProblem,
} from "./proofread";

describe("proofread helpers", () => {
  test("defaults to off with non-empty predefined instructions", () => {
    expect(DEFAULT_PROOFREAD_FORM.on).toBe(false);
    expect(DEFAULT_PROOFREAD_FORM.instructions).toBe(
      DEFAULT_PROOFREAD_INSTRUCTIONS,
    );
    expect(DEFAULT_PROOFREAD_INSTRUCTIONS).toContain("Formatting and proofreading");
    expect(DEFAULT_PROOFREAD_INSTRUCTIONS).toContain("Whole-report coherence");
  });

  test("validates instruction length and allows empty fallback", () => {
    expect(proofreadProblem("")).toBeNull();
    expect(proofreadProblem(DEFAULT_PROOFREAD_INSTRUCTIONS)).toBeNull();
    expect(proofreadProblem("x".repeat(MAX_PROOFREAD_INSTRUCTIONS))).toBeNull();
    expect(
      proofreadProblem("x".repeat(MAX_PROOFREAD_INSTRUCTIONS + 1)),
    ).toContain("under 5000 characters");
  });

  test("parses valid proofread_log.json and rejects malformed input", () => {
    const valid = JSON.stringify({
      applied: [{ search: "typoo", replace: "typo", reason: "Fix spelling." }],
      unresolved: [{ search: "missing", replace: "fixed", reason: "Not found." }],
    });
    expect(parseProofreadLog(valid)).toEqual({
      applied: [{ search: "typoo", replace: "typo", reason: "Fix spelling." }],
      unresolved: [{ search: "missing", replace: "fixed", reason: "Not found." }],
    });
    expect(parseProofreadLog(undefined)).toBeNull();
    expect(parseProofreadLog("{not json")).toBeNull();
    expect(parseProofreadLog('{"applied": []}')).toBeNull();
  });
});
