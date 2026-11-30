import { describe, expect, it } from "vitest";
import { FIRST_RECORDING_NOTICE, RECORDING_NOTICE_VERSION, noticeVersion } from "./recording-notice";

describe("noticeVersion", () => {
  it.each([1, 2, 7])("keeps the whole number %d", (value) => {
    expect(noticeVersion(value)).toBe(value);
  });

  it.each([undefined, null, "2", 0, -1, 1.5, Number.NaN, true, {}])(
    "reads %j as the first wording",
    (value) => {
      expect(noticeVersion(value)).toBe(FIRST_RECORDING_NOTICE);
    },
  );

  it("the wording on the page is never older than the first", () => {
    expect(RECORDING_NOTICE_VERSION).toBeGreaterThanOrEqual(FIRST_RECORDING_NOTICE);
  });
});
