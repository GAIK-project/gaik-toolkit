import { afterEach, describe, expect, it, vi } from "vitest";
import {
  forgetRecordingAnswers,
  recordingAnsweredHere,
  recordingAnsweredOnServer,
  rememberRecordingAnswered,
} from "./recording-answer";

const answering = (body: unknown, status = 200) =>
  vi.fn(async () => new Response(JSON.stringify(body), { status })) as unknown as typeof fetch;

afterEach(() => forgetRecordingAnswers());

describe("the recording answer as the chat knows it", () => {
  it("remembers an answer given in this document for that session only", () => {
    expect(recordingAnsweredHere("a")).toBe(false);
    rememberRecordingAnswered("a");
    expect(recordingAnsweredHere("a")).toBe(true);
    expect(recordingAnsweredHere("b")).toBe(false);
  });

  it.each(["stored", "not_stored"])("takes %s from the server as answered, and remembers it", async (recording) => {
    const fetchImpl = answering({ recording });

    expect(await recordingAnsweredOnServer("s 1", fetchImpl)).toBe(true);
    expect(fetchImpl).toHaveBeenCalledWith("/api/sessions/s%201/recording", { cache: "no-store" });
    expect(recordingAnsweredHere("s 1")).toBe(true);
  });

  it.each([{ recording: "not_asked" }, { recording: null }, {}, null])(
    "keeps asking when the server says %j",
    async (body) => {
      expect(await recordingAnsweredOnServer("s1", answering(body))).toBe(false);
      expect(recordingAnsweredHere("s1")).toBe(false);
    },
  );

  it("keeps asking when the server cannot be read", async () => {
    expect(await recordingAnsweredOnServer("s1", answering({ recording: "stored" }, 502))).toBe(false);
    const failing = vi.fn(async () => {
      throw new TypeError("offline");
    }) as unknown as typeof fetch;
    expect(await recordingAnsweredOnServer("s1", failing)).toBe(false);
    expect(recordingAnsweredHere("s1")).toBe(false);
  });
});
