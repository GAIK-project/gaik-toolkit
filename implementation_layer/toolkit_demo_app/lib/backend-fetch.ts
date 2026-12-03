import { modelLabel } from "@/lib/model-labels";

/**
 * How long the proxy (proxy.ts) waits for the demo API to begin its answer: just
 * under the Route's 15 minutes (openshift/route.yaml), so a page gets the proxy's
 * message rather than the router's.
 *
 * Bun's fetch, which the demo runs on (Dockerfile), gives up by itself after about
 * six minutes. On 2026-12-02 an extraction on Gemma 4 31B on CSC Aitta answered
 * after 500 s, and its result was lost to that timeout, so fetchBackend turns it off
 * and keeps this deadline instead.
 */
export const BACKEND_ANSWER_TIMEOUT_MS = 14 * 60_000;

/** The demo API had not begun its answer when the wait ended. */
export class BackendTimeout extends Error {
  constructor(readonly waitedMs: number) {
    super(`The demo API did not answer within ${Math.round(waitedMs / 1000)} s`);
    this.name = "BackendTimeout";
  }
}

// A runtime's own timeout: Bun's is a DOMException named TimeoutError, Node's
// (undici) a "fetch failed" TypeError whose cause has the code below. The proxy runs
// on Bun; the Node image (Dockerfile.pnpm) keeps undici's 300 s.
function isRuntimeTimeout(error: unknown): boolean {
  const failure = error as { name?: unknown; cause?: { code?: unknown } } | null;
  return (
    failure?.name === "TimeoutError" ||
    failure?.cause?.code === "UND_ERR_HEADERS_TIMEOUT"
  );
}

/**
 * fetch with a deadline for the answer to begin and no other: once the headers are
 * in, the body (an event stream, say) runs on without one. Throws BackendTimeout
 * when the deadline, or a runtime's own timeout, ends the wait.
 */
export async function fetchBackend(
  url: string | URL,
  init: RequestInit,
  timeoutMs: number = BACKEND_ANSWER_TIMEOUT_MS,
): Promise<Response> {
  const started = Date.now();
  const deadline = new AbortController();
  const timer = setTimeout(() => deadline.abort(), timeoutMs);
  try {
    // `timeout: false` is Bun's switch for its own timeout; other runtimes ignore it.
    return await fetch(url, {
      ...init,
      signal: deadline.signal,
      timeout: false,
    } as RequestInit);
  } catch (error) {
    if (deadline.signal.aborted || isRuntimeTimeout(error))
      throw new BackendTimeout(Date.now() - started);
    throw error;
  } finally {
    clearTimeout(timer);
  }
}

/**
 * What a page shows when the demo API did not answer in time: the model the user
 * picked (`provider:model`, the x-gaik-server-model header), when one was.
 */
export function noAnswerMessage(
  serverModel: string | null,
  waitedMs: number,
): string {
  const minutes = Math.max(1, Math.round(waitedMs / 60_000));
  const waited = `${minutes} minute${minutes === 1 ? "" : "s"}`;
  const split = serverModel?.indexOf(":") ?? -1;
  const provider = split > 0 ? serverModel!.slice(0, split) : null;
  const model = split > 0 ? modelLabel(serverModel!.slice(split + 1)) : null;
  const aitta = provider === "aitta";
  const who = model ? `${model}${aitta ? " on CSC Aitta" : ""}` : "The model";
  return (
    `${who} did not finish within ${waited}, so the demo stopped waiting. ` +
    (aitta ? "CSC Aitta's models slow down when many people use them. " : "") +
    "Try a smaller document, or pick a faster model in the model menu."
  );
}
