// Which wording of the recording question a user answered.
//
// The question says what is stored when the user allows it. When that changes,
// the wording gets a new version, and the answer carries the version of the
// wording that was on the page: wizard_api keeps it with the answer and stores
// only what that wording named. Version 1 said the text of messages and replies
// is not stored; version 2 says it is stored when the user allows storing.

/** The first wording, and what an answer that names no version was given to. */
export const FIRST_RECORDING_NOTICE = 1;

/** The wording in lib/i18n.ts (`recordingChoice`) now. Raise it with the wording. */
export const RECORDING_NOTICE_VERSION = 2;

/**
 * The notice version a request named. Anything but a whole number from 1 up
 * (a page rendered before versions existed sends none) is the first wording.
 */
export function noticeVersion(value: unknown): number {
  return typeof value === "number" && Number.isInteger(value) && value >= FIRST_RECORDING_NOTICE
    ? value
    : FIRST_RECORDING_NOTICE;
}
