import { describe, expect, test } from "bun:test";
import { transcriberChoices } from "./transcription";

describe("transcriberChoices", () => {
  test("offers the server's models that gaik's Transcriber takes, not the others", () => {
    // gpt-4o-mini-transcribe is on the server's default list, but the Transcriber
    // refuses it as transcription_model, so a run with it would fail; whisper runs as
    // whisper-1 does.
    expect(
      transcriberChoices(
        ["gpt-4o-transcribe", "gpt-4o-mini-transcribe", "whisper-1", "whisper"],
        "",
      ),
    ).toEqual(["gpt-4o-transcribe", "whisper-1"]);
  });

  test("leaves out a model the server does not offer", () => {
    expect(transcriberChoices(["whisper-1"], "")).toEqual(["whisper-1"]);
    expect(transcriberChoices([], "")).toEqual([]);
  });

  test("keeps the model a loaded configuration names, so the field shows it", () => {
    expect(transcriberChoices(["whisper-1"], "gpt-4o-transcribe")).toEqual([
      "whisper-1",
      "gpt-4o-transcribe",
    ]);
    expect(transcriberChoices(["whisper-1"], "whisper-1")).toEqual([
      "whisper-1",
    ]);
  });
});
