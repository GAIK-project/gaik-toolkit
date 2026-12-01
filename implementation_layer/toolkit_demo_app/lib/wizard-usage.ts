import { Redis } from "@upstash/redis";

// How much each user has used the first Solution Wizard in the browser: the
// sessions they started, the messages they sent, when they last did either and
// what the replies cost (the agent CLI's estimate in US dollars, server key only).
// The proxy counts a request the API accepted, and reads the cost from the reply's
// `cost` event; /admin shows the counts. They live in Upstash Redis next to the
// rate limit and the trial allowance. Without Redis nothing is counted and /admin
// shows no numbers.

export type WizardUseKind = "session" | "message";

export interface WizardUse {
  sessions: number;
  messages: number;
  /** Estimated US dollars, from when costs were first counted. */
  costUsd: number;
  /** ISO time of the last counted request, or null when there is none. */
  lastAt: string | null;
}

/** The part of the Redis client this module uses, so a test can stand in for it. */
export interface WizardUseStore {
  hincrby(key: string, field: string, increment: number): Promise<unknown>;
  hincrbyfloat(key: string, field: string, increment: number): Promise<unknown>;
  hset(key: string, fields: Record<string, string>): Promise<unknown>;
  hgetall(key: string): Promise<Record<string, unknown> | null>;
}

const PREFIX = "gaik-demo:wizard-use:";
/** Every user's cost together, also of users whose grant has ended. */
const TOTAL_KEY = "gaik-demo:wizard-use-total";

let redis: Redis | undefined;
function getStore(): WizardUseStore | null {
  const url = process.env.UPSTASH_REDIS_REST_URL;
  const token = process.env.UPSTASH_REDIS_REST_TOKEN;
  if (!url || !token) return null;
  redis ??= new Redis({ url, token });
  return redis;
}

/** Which use a wizard API request is, or null for one that is not counted. */
export function wizardUseKind(
  method: string,
  pathname: string,
): WizardUseKind | null {
  if (method.toUpperCase() !== "POST") return null;
  if (pathname === "/api/wizard/start") return "session";
  if (pathname.startsWith("/api/wizard/message/")) return "message";
  return null;
}

/** Count one use for the user. Never throws: a count must not fail a request. */
export async function recordWizardUse(
  userId: string,
  kind: WizardUseKind,
  store: WizardUseStore | null = getStore(),
  now: Date = new Date(),
): Promise<void> {
  if (!store) return;
  const key = PREFIX + userId;
  try {
    await Promise.all([
      store.hincrby(key, kind === "session" ? "sessions" : "messages", 1),
      store.hset(key, { lastAt: now.toISOString() }),
    ]);
  } catch (error) {
    console.warn(
      "[wizard-usage] not counted:",
      error instanceof Error ? error.message : error,
    );
  }
}

/** Add a reply's cost to the user's sum and to the total. Never throws. */
export async function recordWizardCost(
  userId: string,
  usd: number,
  store: WizardUseStore | null = getStore(),
): Promise<void> {
  if (!store || !Number.isFinite(usd) || usd <= 0) return;
  try {
    await Promise.all([
      store.hincrbyfloat(PREFIX + userId, "costUsd", usd),
      store.hincrbyfloat(TOTAL_KEY, "costUsd", usd),
    ]);
  } catch (error) {
    console.warn(
      "[wizard-usage] cost not counted:",
      error instanceof Error ? error.message : error,
    );
  }
}

/**
 * The same stream, with `onCost` called for each `cost` event in it. The event is
 * two short lines; a longer line is text and is not kept.
 */
export function tapWizardCost(
  body: ReadableStream<Uint8Array>,
  onCost: (usd: number) => void,
): ReadableStream<Uint8Array> {
  const decoder = new TextDecoder();
  let line = "";
  let event = "";
  const read = (text: string) => {
    for (const char of text) {
      if (char !== "\n") {
        if (line.length < 200) line += char;
        continue;
      }
      if (line.endsWith("\r")) line = line.slice(0, -1);
      if (line.startsWith("event: ")) event = line.slice(7);
      else if (line === "") event = "";
      else if (event === "cost" && line.startsWith("data: ")) {
        try {
          const usd: unknown = JSON.parse(line.slice(6))?.usd;
          if (typeof usd === "number") onCost(usd);
        } catch {
          // Not a cost: the reply goes on.
        }
      }
      line = "";
    }
  };
  return body.pipeThrough(
    new TransformStream<Uint8Array, Uint8Array>({
      transform(chunk, controller) {
        controller.enqueue(chunk);
        read(decoder.decode(chunk, { stream: true }));
      },
    }),
  );
}

function amount(value: unknown): number {
  const n = Number(value);
  return Number.isFinite(n) && n > 0 ? n : 0;
}

/** Every user's estimated cost together, or null when it is not known. */
export async function readWizardTotalCost(
  store: WizardUseStore | null = getStore(),
): Promise<number | null> {
  if (!store) return null;
  try {
    return amount((await store.hgetall(TOTAL_KEY))?.costUsd);
  } catch (error) {
    console.warn(
      "[wizard-usage] total not read:",
      error instanceof Error ? error.message : error,
    );
    return null;
  }
}

function count(value: unknown): number {
  const n = Number(value);
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : 0;
}

/**
 * The counts for these users, by user id. Null when nothing is counted (no
 * Redis, or it did not answer), so the page can say so instead of showing zeros.
 */
export async function readWizardUse(
  userIds: string[],
  store: WizardUseStore | null = getStore(),
): Promise<Record<string, WizardUse> | null> {
  if (!store) return null;
  try {
    const rows = await Promise.all(
      userIds.map((id) => store.hgetall(PREFIX + id)),
    );
    return Object.fromEntries(
      userIds.map((id, i) => [
        id,
        {
          sessions: count(rows[i]?.sessions),
          messages: count(rows[i]?.messages),
          costUsd: amount(rows[i]?.costUsd),
          lastAt:
            typeof rows[i]?.lastAt === "string"
              ? (rows[i]?.lastAt as string)
              : null,
        },
      ]),
    );
  } catch (error) {
    console.warn(
      "[wizard-usage] not read:",
      error instanceof Error ? error.message : error,
    );
    return null;
  }
}
