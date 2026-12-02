import { afterEach, expect, test } from "bun:test";
import {
  BACKEND_ANSWER_TIMEOUT_MS,
  BackendTimeout,
  fetchBackend,
  noAnswerMessage,
} from "./backend-fetch";

// The proxy's request to the demo API waits up to its own deadline for the answer
// to begin, with Bun's built-in timeout off: on 2026-12-02 a 500 s run on Gemma 4
// 31B was lost to that timeout. The backend is a fetch stub.

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

let seen: RequestInit | undefined;
function backend(answer: (init: RequestInit) => Promise<Response>) {
  globalThis.fetch = (async (_input: RequestInfo | URL, init?: RequestInit) => {
    seen = init;
    return answer(init!);
  }) as typeof fetch;
}

// Answers only when the request is aborted, like an API that never answers.
const never = (init: RequestInit) =>
  new Promise<Response>((_resolve, reject) =>
    init.signal!.addEventListener("abort", () =>
      reject(new DOMException("This operation was aborted", "AbortError")),
    ),
  );

test("the wait is bounded just under the Route's 15 minutes", () => {
  expect(BACKEND_ANSWER_TIMEOUT_MS).toBe(14 * 60_000);
});

test("Bun's own timeout is turned off and the request goes out as given", async () => {
  backend(async () => Response.json({ ok: true }));
  const response = await fetchBackend("http://api.test/extract", {
    method: "POST",
    redirect: "error",
  });
  expect(await response.json()).toEqual({ ok: true });
  expect((seen as { timeout?: unknown }).timeout).toBe(false);
  expect(seen?.method).toBe("POST");
  expect(seen?.redirect).toBe("error");
  expect(seen?.signal?.aborted).toBe(false);
});

test("an API that does not answer by the deadline ends the wait", async () => {
  backend(never);
  const started = Date.now();
  const failure = await fetchBackend("http://api.test/extract", {}, 50).catch(
    (error: unknown) => error,
  );
  expect(failure).toBeInstanceOf(BackendTimeout);
  expect((failure as BackendTimeout).waitedMs).toBeGreaterThanOrEqual(45);
  expect(Date.now() - started).toBeLessThan(2000);
  expect(seen?.signal?.aborted).toBe(true);
});

test("once the answer has begun, its stream runs past the deadline", async () => {
  backend(async () => {
    const body = new ReadableStream<Uint8Array>({
      async start(controller) {
        controller.enqueue(new TextEncoder().encode("data: 1\n\n"));
        await Bun.sleep(150);
        controller.enqueue(new TextEncoder().encode("data: 2\n\n"));
        controller.close();
      },
    });
    return new Response(body, {
      headers: { "content-type": "text/event-stream" },
    });
  });
  const response = await fetchBackend("http://api.test/events", {}, 50);
  expect(await response.text()).toBe("data: 1\n\ndata: 2\n\n");
  expect(seen?.signal?.aborted).toBe(false);
});

test("a runtime's own timeout is reported as the same timeout", async () => {
  // Bun's, should a version ignore `timeout: false`.
  backend(async () => {
    throw new DOMException("The operation timed out.", "TimeoutError");
  });
  expect(
    await fetchBackend("http://api.test/x", {}).catch((e: unknown) => e),
  ).toBeInstanceOf(BackendTimeout);
  // Node's undici.
  backend(async () => {
    throw new TypeError("fetch failed", {
      cause: { code: "UND_ERR_HEADERS_TIMEOUT" },
    });
  });
  expect(
    await fetchBackend("http://api.test/x", {}).catch((e: unknown) => e),
  ).toBeInstanceOf(BackendTimeout);
});

test("an API that cannot be reached is not reported as slow", async () => {
  const refused = new TypeError("fetch failed: connect ECONNREFUSED");
  backend(async () => {
    throw refused;
  });
  expect(
    await fetchBackend("http://api.test/x", {}).catch((e: unknown) => e),
  ).toBe(refused);
});

test("the message names the model the user picked", () => {
  const aitta = noAnswerMessage("aitta:google/gemma-4-31b-it", 14 * 60_000);
  expect(aitta).toStartWith(
    "Gemma 4 31B on CSC Aitta did not finish within 14 minutes",
  );
  expect(aitta).toContain("CSC Aitta's models slow down");
  expect(aitta).toContain("pick a faster model");

  const azure = noAnswerMessage("azure:gpt-6.2-sol", 6 * 60_000);
  expect(azure).toStartWith("GPT-6.2 Sol did not finish within 6 minutes");
  expect(azure).not.toContain("Aitta");

  expect(noAnswerMessage(null, 60_000)).toStartWith(
    "The model did not finish within 1 minute,",
  );
});
