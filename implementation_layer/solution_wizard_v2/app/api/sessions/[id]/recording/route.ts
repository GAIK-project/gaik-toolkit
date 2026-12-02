// The user's answer to whether a session's usage data may be stored for
// monitoring.
//
// A session starts without the answer: its chat asks before the wizard's
// first reply, and the answer is given here, once. Until it is "stored",
// wizard_api sends none of the session's traces anywhere. `notice` is the
// version of the wording the page showed (lib/recording-notice.ts); it is kept
// with the answer, and a request that names none answered the first wording.
//
// POST: 200: taken, with the version of the wording that stands in `notice`: not
// the page's own when the same answer was already given to another wording.
// 409: the session already has the other answer, named in
// `recording`, with the version of the wording it was given to in `notice`, or
// "unknown" there for a wording this app does not know. 400: not one of the two
// answers, or a wording version later than the one there is.
//
// GET: the answer the session has now, as `recording` ("not_asked" before
// one, null from an API that does not ask). The chat reads it when its page
// may be an old copy (the browser's Back restores one), so a question
// answered before is not asked again.

import { NextRequest } from "next/server";
import { revalidatePath } from "next/cache";
import { requireOwnedSession } from "@/lib/session-access";
import { answerSessionRecording } from "@/lib/sessions";
import { noticeVersion } from "@/lib/recording-notice";
import { withLogging } from "@/lib/with-logging";
import { setContextUserId, getTraceId } from "@/lib/request-context";
import { logger } from "@/lib/logger";
import { audit } from "@/lib/audit";

export const dynamic = "force-dynamic";

export const GET = withLogging("session.recording.read", async (
  _req: NextRequest,
  { params }: { params: Promise<{ id: string }> },
) => {
  const { id } = await params;
  const owned = await requireOwnedSession(id);
  if (!owned) {
    return new Response("Session not found", { status: 404 });
  }
  setContextUserId(owned.user.email);
  return Response.json(
    { recording: owned.session.recording ?? null },
    { headers: { "Cache-Control": "no-store" } },
  );
});

export const POST = withLogging("session.recording", async (
  req: NextRequest,
  { params }: { params: Promise<{ id: string }> },
) => {
  const { id } = await params;
  const owned = await requireOwnedSession(id);
  if (!owned) {
    return new Response("Session not found", { status: 404 });
  }
  setContextUserId(owned.user.email);

  const body = (await req.json().catch(() => null)) as { answer?: unknown; notice?: unknown } | null;
  const answer = body?.answer;
  if (answer !== "stored" && answer !== "not_stored") {
    return Response.json({ error: "invalid_answer" }, { status: 400 });
  }

  const notice = noticeVersion(body?.notice);
  if (notice === null) {
    // A wording later than the one this service shows: nobody was shown it.
    return Response.json({ error: "invalid_notice" }, { status: 400 });
  }
  const result = await answerSessionRecording(id, answer, notice);
  // With the wording's version: what the user was told is part of what they answered.
  const record = { actor: owned.user.email, resource: { type: "session", id }, traceId: getTraceId(), notice };
  if (result.status === "ok") {
    // Who answered what, and when: the answer decides what leaves the service. The wording
    // is the one that stands: the same answer may have been given first, elsewhere, to
    // another wording, and then `shown` says which one this page showed.
    audit("session.recording", {
      ...record,
      notice: result.notice,
      ...(result.notice === notice ? {} : { shown: notice }),
      outcome: "success",
      answer,
    });
    // The session's page reads the answer with the session.
    revalidatePath(`/sessions/${id}`);
    // With the wording that stands, so the page can say so when it is not the one it showed.
    return Response.json({ recording: answer, notice: result.notice });
  }
  if (result.status === "answered") {
    // The other answer stands. The page is told which, to say so to the user.
    audit("session.recording", { ...record, outcome: "denied", answer, reason: "already_answered" });
    revalidatePath(`/sessions/${id}`);
    return Response.json(
      { error: "already_answered", recording: result.inForce, notice: result.notice },
      { status: 409 },
    );
  }
  audit("session.recording", { ...record, outcome: "error", answer });
  logger.error({ traceId: getTraceId(), sessionId: id }, "session.recording upstream failed");
  return Response.json({ error: "upstream" }, { status: 502 });
});
