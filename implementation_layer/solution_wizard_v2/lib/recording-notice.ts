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

/** Whether the wording of that version says the text of messages and replies is stored. */
export function noticeNamesText(version: number): boolean {
  return NAMES_TEXT[version] ?? false;
}

/** What each wording says of the text; a new wording is added here with what it says. */
const NAMES_TEXT: Record<number, boolean> = { 1: false, 2: true };

/** The wording an answer that stands was given to, when this app does not know that wording. */
export const UNKNOWN_NOTICE = "unknown";

/** A wording this app knows, or `UNKNOWN_NOTICE` for one it does not. */
export type StandingNotice = number | typeof UNKNOWN_NOTICE;

/**
 * What the wording of an answer that stands says of the text of messages:
 * "text" (stored), "no_text" (not stored), or "unknown" for a wording this app
 * does not know, such as one a newer API added. Nothing may be claimed of an
 * unknown wording either way. A value that names no wording at all is the first.
 */
export function standingNoticeSays(notice: unknown): "text" | "no_text" | "unknown" {
  if (typeof notice !== "number") return notice === UNKNOWN_NOTICE ? "unknown" : "no_text";
  if (!(notice in NAMES_TEXT)) return "unknown";
  return NAMES_TEXT[notice] ? "text" : "no_text";
}

/**
 * The notice version a request named, or null for one nobody was shown: a
 * whole number later than the wording there is now. A request that names none,
 * or anything that is not a version (a page rendered before versions existed
 * sends none), answered the first wording.
 */
export function noticeVersion(value: unknown): number | null {
  if (typeof value !== "number" || !Number.isInteger(value) || value < FIRST_RECORDING_NOTICE) {
    return FIRST_RECORDING_NOTICE;
  }
  return value <= RECORDING_NOTICE_VERSION ? value : null;
}
