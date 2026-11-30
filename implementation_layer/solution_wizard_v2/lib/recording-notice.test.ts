import { describe, expect, it } from "vitest";
import {
  FIRST_RECORDING_NOTICE,
  RECORDING_NOTICE_VERSION,
  noticeNamesText,
  noticeVersion,
} from "./recording-notice";

describe("noticeVersion", () => {
  it.each([1, 2])("keeps the version %d of a wording there is", (value) => {
    expect(noticeVersion(value)).toBe(value);
  });

  it.each([3, 7])("has no version for %d, later than the wording there is", (value) => {
    expect(value).toBeGreaterThan(RECORDING_NOTICE_VERSION);
    expect(noticeVersion(value)).toBeNull();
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

describe("noticeNamesText", () => {
  it("the first wording said the text is not stored, the second says it is", () => {
    expect(noticeNamesText(1)).toBe(false);
    expect(noticeNamesText(2)).toBe(true);
  });

  it.each([0, 3, 7])("a wording nobody knows (%d) names nothing", (version) => {
    expect(noticeNamesText(version)).toBe(false);
  });

  it("the wording on the page is one whose meaning is listed", () => {
    expect(noticeNamesText(RECORDING_NOTICE_VERSION)).toBe(true);
  });
});
