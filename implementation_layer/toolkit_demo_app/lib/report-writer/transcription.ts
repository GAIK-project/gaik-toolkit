// Report Writer v1: the transcription models its form offers. Pure functions only.

/**
 * The transcription models Report Writer v1 offers: the server's list of those gaik's
 * Transcriber runs (`report_models.transcription`, which the route checks). A model a
 * loaded configuration names stays in the list, so the field shows it; the route still
 * refuses one that is not on the server's list.
 */
export function transcriberChoices(
  offered: string[],
  current: string,
): string[] {
  return current && !offered.includes(current)
    ? [...offered, current]
    : offered;
}
