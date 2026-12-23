import { describe, expect, test } from "bun:test";
import { existsSync } from "node:fs";
import {
  EXAMPLES,
  activeSegment,
  applyChanges,
  availableEngines,
  changedParts,
  differingWords,
  engineById,
  engineRequest,
  languageMatters,
  pickedEngines,
  formatTime,
  hasSpeakers,
  segmentsToText,
  speakerNames,
  speakerStats,
  wordCount,
  type DiffPart,
  type Segment,
} from "./transcriber-data";

const seg = (
  start: number,
  end: number,
  speaker: string | null,
  text: string,
): Segment => ({ start, end, speaker, text });

const TALK: Segment[] = [
  seg(0, 4, "SPEAKER_01", "Hello there everyone"),
  seg(4, 6, "SPEAKER_00", "Thanks"),
  seg(6, 12, "SPEAKER_01", "Let us begin the meeting"),
];

test("every example file exists", () => {
  for (const example of EXAMPLES) {
    expect(existsSync(`public${example.url}`)).toBe(true);
    expect(example.url.endsWith(example.fileName)).toBe(true);
  }
});

test("formatTime", () => {
  expect(formatTime(0)).toBe("0:00");
  expect(formatTime(83.4)).toBe("1:23");
  expect(formatTime(3723)).toBe("1:02:03");
  expect(formatTime(null)).toBe("–");
});

test("wordCount", () => {
  expect(wordCount("  a  b\nc ")).toBe(3);
  expect(wordCount("")).toBe(0);
});

describe("speakers", () => {
  test("named in the order they first speak", () => {
    expect([...speakerNames(TALK).values()]).toEqual([
      "Speaker 1",
      "Speaker 2",
    ]);
    expect(speakerNames(TALK).get("SPEAKER_01")).toBe("Speaker 1");
  });
  test("timed segments without a speaker are not a conversation", () => {
    expect(hasSpeakers([seg(0, 1, "UNKNOWN", "a"), seg(1, 2, null, "b")])).toBe(
      false,
    );
    expect(hasSpeakers(TALK)).toBe(true);
  });
  test("talk time, words, turns and shares", () => {
    const [first, second] = speakerStats(TALK);
    expect(first.name).toBe("Speaker 1");
    expect(first.seconds).toBe(10);
    expect(first.words).toBe(8);
    expect(first.turns).toBe(2);
    expect(second.seconds).toBe(2);
    expect(first.share + second.share).toBeCloseTo(1);
  });
});

test("activeSegment finds the segment that is playing", () => {
  expect(activeSegment(TALK, 0)).toBe(0);
  expect(activeSegment(TALK, 5.9)).toBe(1);
  expect(activeSegment(TALK, 12)).toBe(-1);
});

test("segmentsToText labels the speakers", () => {
  expect(segmentsToText(TALK).split("\n")[1]).toBe("[0:04] Speaker 2: Thanks");
  expect(segmentsToText([seg(65, 70, "UNKNOWN", " x ")])).toBe("[1:05] x");
});

describe("reviewing the changes", () => {
  const parts: DiffPart[] = [
    { kind: "equal", original: "Hello", corrected: "Hello" },
    { kind: "replace", original: "wrold", corrected: "world" },
    { kind: "equal", original: "and", corrected: "and" },
    { kind: "delete", original: "uh", corrected: "" },
    { kind: "insert", original: "", corrected: "everyone" },
  ];
  test("lists only the parts that differ", () => {
    expect(changedParts(parts)).toEqual([1, 3, 4]);
  });
  test("accepting all gives the corrected text", () => {
    expect(applyChanges(parts, new Set([1, 3, 4]))).toBe(
      "Hello world and everyone",
    );
  });
  test("accepting none gives the original text", () => {
    expect(applyChanges(parts, new Set())).toBe("Hello wrold and uh");
  });
  test("accepting some mixes the two", () => {
    expect(applyChanges(parts, new Set([1]))).toBe("Hello world and uh");
  });
});

describe("models", () => {
  test("Finnish Whisper always asks the HH server for Finnish", () => {
    expect(engineRequest("hh-fi", "en")).toEqual({
      language: "fi",
      preferLocalFirst: true,
    });
  });
  test("Whisper large never sends Finnish, which would switch models", () => {
    expect(engineRequest("hh-large", "fi").language).toBe("auto");
    expect(engineRequest("hh-large", "en").language).toBe("en");
  });
  test("OpenAI takes the language as set and skips the HH server", () => {
    expect(engineRequest("openai", "fi")).toEqual({
      language: "fi",
      preferLocalFirst: false,
    });
  });
  test("Gemini is named in the request and takes the language as set", () => {
    expect(engineRequest("gemini", "fi")).toEqual({
      language: "fi",
      preferLocalFirst: false,
      transcriptionModel: "gemini-4-hydrogen",
    });
    expect(engineRequest("openai", "fi").transcriptionModel).toBeUndefined();
  });
  test("Gemini is shown only to a user the server lists it for", () => {
    const ids = (offered: string[]) =>
      availableEngines(offered).map((engine) => engine.id);
    expect(ids([])).toEqual(["hh-fi", "hh-large", "openai"]);
    expect(ids(["gemini-4-hydrogen"])).toEqual([
      "hh-fi",
      "hh-large",
      "openai",
      "gemini",
    ]);
  });
  test("the dialect model is named, reads Finnish and runs on the HH server", () => {
    expect(engineRequest("fi-dialects", "en")).toEqual({
      language: "fi",
      preferLocalFirst: true,
      transcriptionModel: "whisper_fi_dialects",
    });
    // It times the text and tells speakers apart like the server's Whisper.
    expect(engineById("fi-dialects").server).toBe(true);
  });
  test("the dialect model is shown where the server lists it, after Finnish Whisper", () => {
    const ids = (offered: string[]) =>
      availableEngines(offered).map((engine) => engine.id);
    expect(ids(["whisper_fi_dialects"])).toEqual([
      "hh-fi",
      "fi-dialects",
      "hh-large",
      "openai",
    ]);
    expect(
      pickedEngines(["fi-dialects"], availableEngines(["whisper_fi_dialects"])),
    ).toEqual(["fi-dialects"]);
    expect(pickedEngines(["fi-dialects"], availableEngines([]))).toEqual([
      "hh-fi",
    ]);
  });
  test("before the server's list is known, the models open to everyone show", () => {
    expect(availableEngines(null).map((engine) => engine.id)).toEqual([
      "hh-fi",
      "fi-dialects",
      "hh-large",
      "openai",
    ]);
  });
  test("a picked model that is no longer on offer is not run", () => {
    const without = availableEngines([]);
    expect(pickedEngines(["openai", "gemini"], without)).toEqual(["openai"]);
    expect(pickedEngines(["gemini"], without)).toEqual(["hh-fi"]);
    expect(
      pickedEngines(["gemini"], availableEngines(["gemini-4-hydrogen"])),
    ).toEqual(["gemini"]);
  });
  test("no example picks a model some users cannot run", () => {
    for (const example of EXAMPLES)
      for (const id of example.options.engines ?? [])
        expect(engineById(id).model).toBeUndefined();
  });
  test("the language matters unless only the Finnish models run", () => {
    expect(languageMatters(["hh-fi"])).toBe(false);
    expect(languageMatters(["fi-dialects"])).toBe(false);
    expect(languageMatters(["hh-fi", "fi-dialects"])).toBe(false);
    expect(languageMatters(["hh-fi", "openai"])).toBe(true);
    expect(languageMatters(["fi-dialects", "hh-large"])).toBe(true);
  });
  test("every example names known models", () => {
    for (const example of EXAMPLES)
      for (const id of example.options.engines ?? [])
        expect(engineById(id).id).toBe(id);
  });
});

describe("differingWords", () => {
  test("marks the words that are not shared, ignoring case and punctuation", () => {
    expect(
      differingWords(
        "Kometankuja 6, keskiviikko.",
        "kometankuja kuusi keskiviikko",
      ),
    ).toEqual([false, true, false]);
  });
  test("an added word is marked", () => {
    expect(differingWords("a b", "a x b")).toEqual([false, true, false]);
  });
  test("texts too long to compare give null", () => {
    const long = "sana ".repeat(2001);
    expect(differingWords(long, long)).toBeNull();
  });
});
