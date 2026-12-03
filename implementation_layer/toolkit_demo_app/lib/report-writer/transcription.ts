// Report Writer v1: the transcription models its form offers. Pure functions only.

/**
 * The names gaik's Transcriber takes as `transcription_model`
 * (`ALLOWED_TRANSCRIPTION_MODELS` in gaik's transcriber), less `whisper_local`, which
 * needs an endpoint the report runs do not pass, and `whisper`, which runs as
 * `whisper-1` does. Report Writer v1 hands its choice to that constructor, which
 * refuses any other name, a deployment name too.
 */
const TRANSCRIBER_MODELS = ["gpt-4o-transcribe", "whisper-1"];

/**
 * The transcription models Report Writer v1 offers: those of the server's list
 * (`offered`, which its route checks) that gaik's Transcriber takes. A model a loaded
 * configuration names stays in the list, so the field shows it; the route still refuses
 * one the server does not offer.
 */
export function transcriberChoices(
  offered: string[],
  current: string,
): string[] {
  const choices = offered.filter((name) => TRANSCRIBER_MODELS.includes(name));
  return current && !choices.includes(current)
    ? [...choices, current]
    : choices;
}
