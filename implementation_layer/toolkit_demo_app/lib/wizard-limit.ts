import { Ratelimit } from "@upstash/ratelimit";
import { Redis } from "@upstash/redis";
import {
  checkRateLimit,
  LIMITER_RETRY,
  type LimitRefusal,
} from "@/lib/rate-limit";

// How many messages one user may send to the first Solution Wizard in a day (UTC).
// The API bounds one session (messages and the agent's estimated cost), but a user
// can start another at once, so this bounds the user. Messages are counted, not
// sessions: the page starts a session each time it loads. The counts live in
// Upstash Redis; while the configured Redis does not answer, messages are refused.

const DEFAULT_MESSAGES_PER_DAY = 40;

/** Read when the process starts counting; a value that is no positive integer is the default. */
export function wizardMessagesPerDay(
  raw: string | undefined = process.env.WIZARD_MESSAGES_PER_DAY,
): number {
  const value = raw?.trim() ?? "";
  return /^[1-9]\d*$/.test(value) ? Number(value) : DEFAULT_MESSAGES_PER_DAY;
}

let limiter: Ratelimit | undefined;
function getLimiter(): Ratelimit | null {
  const url = process.env.UPSTASH_REDIS_REST_URL;
  const token = process.env.UPSTASH_REDIS_REST_TOKEN;
  if (!url || !token) return null;
  limiter ??= new Ratelimit({
    redis: new Redis({ url, token, retry: LIMITER_RETRY }),
    limiter: Ratelimit.fixedWindow(wizardMessagesPerDay(), "1 d"),
    prefix: "gaik-demo:wizard-day",
    analytics: false,
  });
  return limiter;
}

/**
 * Count one message for the user, also one the API then refuses. Null when it may
 * be sent. Without the limit's headers: with them the page counts down seconds
 * instead of saying this text.
 */
export async function wizardMessageRefusal(
  userId: string,
  store: Pick<Ratelimit, "limit"> | null = getLimiter(),
): Promise<LimitRefusal | null> {
  const refusal = await checkRateLimit(
    store,
    userId,
    "You've used today's messages in the first wizard. You can continue after midnight UTC.",
    "[wizard-limit]",
  );
  return refusal && { status: refusal.status, error: refusal.error };
}
