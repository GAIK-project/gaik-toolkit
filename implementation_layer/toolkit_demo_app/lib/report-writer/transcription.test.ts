import { describe, expect, test } from "bun:test";
import { transcriberChoices } from "./transcription";

describe("transcriberChoices", () => {
  test("offers the server's list as it is when nothing is chosen", () => {
    expect(transcriberChoices(["gpt-4o-transcribe", "whisper-1"], "")).toEqual([
      "gpt-4o-transcribe",
      "whisper-1",
    ]);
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
