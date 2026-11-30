import { describe, expect, it } from "vitest";
import {
  FIRST_RECORDING_NOTICE,
  RECORDING_NOTICE_VERSION,
  UNKNOWN_NOTICE,
  noticeNamesText,
  noticeVersion,
  standingNoticeSays,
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

describe("standingNoticeSays", () => {
  it("says what a wording it knows says of the text", () => {
    expect(standingNoticeSays(1)).toBe("no_text");
    expect(standingNoticeSays(2)).toBe("text");
  });

  it.each([3, 7, UNKNOWN_NOTICE])("claims nothing of a wording it does not know (%j)", (notice) => {
    expect(standingNoticeSays(notice)).toBe("unknown");
  });

  it.each([undefined, null, "2", {}])("takes a value that names no wording (%j) as the first", (notice) => {
    expect(standingNoticeSays(notice)).toBe("no_text");
  });

  it("knows the wording on the page", () => {
    expect(standingNoticeSays(RECORDING_NOTICE_VERSION)).toBe("text");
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
