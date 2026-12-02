import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

// The route's collaborators are mocked so the test exercises only the routing
// logic: the owner check, the two answers, and what the session library's
// result becomes.
vi.mock("@/lib/session-access", () => ({
  requireOwnedSession: vi.fn(),
}));
vi.mock("@/lib/sessions", () => ({
  answerSessionRecording: vi.fn(),
}));
vi.mock("next/cache", () => ({ revalidatePath: vi.fn() }));
vi.mock("@/lib/audit", () => ({ audit: vi.fn() }));

import { GET, POST } from "@/app/api/sessions/[id]/recording/route";
import { requireOwnedSession } from "@/lib/session-access";
import { answerSessionRecording } from "@/lib/sessions";
import { audit } from "@/lib/audit";

function post(body: unknown) {
  const req = new NextRequest("http://localhost/api/sessions/s1/recording", {
    method: "POST",
    body: JSON.stringify(body),
  });
  return POST(req, { params: Promise.resolve({ id: "s1" }) });
}

beforeEach(() => {
  vi.mocked(requireOwnedSession).mockResolvedValue({
    user: { email: "dev@gaik.local" },
    session: { id: "s1", step: 1 },
  } as never);
  // Taken as sent: the wording that stands is the one the page showed.
  vi.mocked(answerSessionRecording).mockImplementation(async (_id, _answer, notice = 1) => ({
    status: "ok",
    notice,
  }));
});

afterEach(() => vi.clearAllMocks());

describe("POST /sessions/[id]/recording", () => {
  it("answers 404 for a session that is not the signed-in user's, and answers nothing", async () => {
    vi.mocked(requireOwnedSession).mockResolvedValue(null);

    const res = await post({ answer: "stored" });

    expect(res.status).toBe(404);
    expect(answerSessionRecording).not.toHaveBeenCalled();
  });

  it.each(["stored", "not_stored"])("passes the answer %s on", async (answer) => {
    const res = await post({ answer });

    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ recording: answer, notice: 1 });
    expect(answerSessionRecording).toHaveBeenCalledWith("s1", answer, 1);
  });

  it.each([
    { shown: 1, standing: 2 },
    { shown: 2, standing: 1 },
    { shown: 2, standing: "unknown" as const },
  ])(
    "names the wording that stands ($standing) when the same answer was first given to another than the page's ($shown)",
    async ({ shown, standing }) => {
      // Another tab gave the same answer first, to its own wording: that one decides what is stored.
      vi.mocked(answerSessionRecording).mockResolvedValue({ status: "ok", notice: standing });

      const res = await post({ answer: "stored", notice: shown });

      expect(res.status).toBe(200);
      expect(await res.json()).toEqual({ recording: "stored", notice: standing });
      // The audit line names what was agreed, and what this page showed.
      expect(audit).toHaveBeenLastCalledWith(
        "session.recording",
        expect.objectContaining({ outcome: "success", answer: "stored", notice: standing, shown }),
      );
    },
  );

  it("adds nothing to the audit line when the wording that stands is the page's own", async () => {
    await post({ answer: "stored", notice: 2 });

    const [, record] = vi.mocked(audit).mock.calls.at(-1) as [string, Record<string, unknown>];
    expect(record.notice).toBe(2);
    expect("shown" in record).toBe(false);
  });

  it("passes on the version of the wording the page showed", async () => {
    await post({ answer: "stored", notice: 2 });

    expect(answerSessionRecording).toHaveBeenCalledWith("s1", "stored", 2);
    // What the user was told is part of what they answered.
    expect(audit).toHaveBeenLastCalledWith(
      "session.recording",
      expect.objectContaining({ outcome: "success", answer: "stored", notice: 2 }),
    );
  });

  it.each([3, 7])("refuses %j as a wording nobody was shown, and answers nothing", async (notice) => {
    const res = await post({ answer: "stored", notice });

    expect(res.status).toBe(400);
    expect(await res.json()).toEqual({ error: "invalid_notice" });
    expect(answerSessionRecording).not.toHaveBeenCalled();
  });

  it.each([undefined, null, "2", 0, -1, 1.5, true])(
    "takes %j as an answer to the first wording",
    async (notice) => {
      await post({ answer: "stored", notice });

      expect(answerSessionRecording).toHaveBeenCalledWith("s1", "stored", 1);
    },
  );

  it.each([{ answer: "not_asked" }, { answer: true }, {}, null])("refuses %j as an answer", async (body) => {
    const res = await post(body);

    expect(res.status).toBe(400);
    expect(answerSessionRecording).not.toHaveBeenCalled();
  });

  it("answers 409 with the answer that stands when the session already has the other one", async () => {
    vi.mocked(answerSessionRecording).mockResolvedValue({ status: "answered", inForce: "stored", notice: 2 });

    const res = await post({ answer: "not_stored" });

    expect(res.status).toBe(409);
    // With the wording the standing answer was given to: the page says whether text is stored.
    expect(await res.json()).toEqual({ error: "already_answered", recording: "stored", notice: 2 });
  });

  it("passes on that the standing answer was given to a wording this app does not know", async () => {
    vi.mocked(answerSessionRecording).mockResolvedValue({ status: "answered", inForce: "stored", notice: "unknown" });

    const res = await post({ answer: "not_stored" });

    expect(res.status).toBe(409);
    expect(await res.json()).toEqual({ error: "already_answered", recording: "stored", notice: "unknown" });
  });

  it("leaves an audit record of the answer, and of a refused one", async () => {
    await post({ answer: "not_stored" });
    expect(audit).toHaveBeenLastCalledWith(
      "session.recording",
      expect.objectContaining({
        actor: "dev@gaik.local",
        resource: { type: "session", id: "s1" },
        outcome: "success",
        answer: "not_stored",
      }),
    );

    vi.mocked(answerSessionRecording).mockResolvedValue({ status: "answered", inForce: "not_stored", notice: 1 });
    await post({ answer: "stored" });
    expect(audit).toHaveBeenLastCalledWith(
      "session.recording",
      expect.objectContaining({ outcome: "denied", answer: "stored", reason: "already_answered" }),
    );
  });

  it("answers 502 when the answer could not be given", async () => {
    vi.mocked(answerSessionRecording).mockResolvedValue({ status: "failed" });

    expect((await post({ answer: "stored" })).status).toBe(502);
  });
});

describe("GET /sessions/[id]/recording", () => {
  const get = () =>
    GET(new NextRequest("http://localhost/api/sessions/s1/recording"), { params: Promise.resolve({ id: "s1" }) });

  it.each(["stored", "not_stored", "not_asked"])("says the session's answer is %s, uncached", async (recording) => {
    vi.mocked(requireOwnedSession).mockResolvedValue({
      user: { email: "dev@gaik.local" },
      session: { id: "s1", step: 1, recording },
    } as never);

    const res = await get();

    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ recording });
    expect(res.headers.get("Cache-Control")).toBe("no-store");
  });

  it("says null for a session from an API that does not ask", async () => {
    expect(await (await get()).json()).toEqual({ recording: null });
  });

  it("answers 404 for a session that is not the signed-in user's", async () => {
    vi.mocked(requireOwnedSession).mockResolvedValue(null);

    expect((await get()).status).toBe(404);
  });
});
