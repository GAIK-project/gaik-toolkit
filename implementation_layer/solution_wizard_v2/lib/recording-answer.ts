/**
 * Whether a session's recording question has its answer, as the chat knows it.
 *
 * The session's page says whether to ask (`recording` is "not_asked"), but
 * the page can be an old copy: the browser's Back restores the one from
 * before the answer, and a page opened in another tab before the answer was
 * given there still asks. The chat mounts again on such a page, so what it
 * held in its own state is gone. It remembers here the sessions answered in
 * this document, and reads the session's answer from the server
 * (`GET /api/sessions/[id]/recording`) when the page asks.
 */

const answeredHere = new Set<string>();

/** The answer was given (or found given) for this session in this document. */
export function rememberRecordingAnswered(sessionId: string): void {
  answeredHere.add(sessionId);
}

/** True when this document already knows the session has its answer. */
export function recordingAnsweredHere(sessionId: string): boolean {
  return answeredHere.has(sessionId);
}

/**
 * True when the server says the session has its answer, and remembers it.
 * False when it has none, or when the server cannot be read: the question
 * then stays, as the page has it.
 */
export async function recordingAnsweredOnServer(
  sessionId: string,
  fetchImpl: typeof fetch = fetch,
): Promise<boolean> {
  try {
    const res = await fetchImpl(`/api/sessions/${encodeURIComponent(sessionId)}/recording`, {
      cache: "no-store",
    });
    if (!res.ok) return false;
    const body = (await res.json().catch(() => null)) as { recording?: unknown } | null;
    const answered = body?.recording === "stored" || body?.recording === "not_stored";
    if (answered) rememberRecordingAnswered(sessionId);
    return answered;
  } catch {
    return false;
  }
}

/** For tests: forget what this document remembered. */
export function forgetRecordingAnswers(): void {
  answeredHere.clear();
}
