import { expect, test } from "bun:test";
import { LIMITER_UNAVAILABLE } from "./rate-limit";
import { wizardMessageRefusal, wizardMessagesPerDay } from "./wizard-limit";

type Limit = Parameters<typeof wizardMessageRefusal>[1];

/** A limiter that lets `max` requests per key through. */
function limiter(max: number) {
  const used = new Map<string, number>();
  return {
    async limit(key: string) {
      const n = (used.get(key) ?? 0) + 1;
      used.set(key, n);
      return {
        success: n <= max,
        limit: max,
        remaining: Math.max(0, max - n),
        reset: 0,
        pending: Promise.resolve(),
      };
    },
  } as unknown as NonNullable<Limit>;
}

test("a user's messages run up to the limit, and each user has their own", async () => {
  const store = limiter(2);
  expect(await wizardMessageRefusal("u1", store)).toBeNull();
  expect(await wizardMessageRefusal("u1", store)).toBeNull();
  const refusal = await wizardMessageRefusal("u1", store);
  expect(refusal?.status).toBe(429);
  expect(refusal?.error).toContain("today's messages");
  // With the reset header the page would show a countdown instead of the text.
  expect(refusal?.headers).toBeUndefined();
  expect(await wizardMessageRefusal("u2", store)).toBeNull();
});

test("a store that fails or times out refuses, and no store does not limit", async () => {
  const broken = {
    async limit() {
      throw new Error("unreachable");
    },
  } as unknown as NonNullable<Limit>;
  const slow = {
    async limit() {
      return { success: true, reason: "timeout" };
    },
  } as unknown as NonNullable<Limit>;
  for (const store of [broken, slow])
    expect(await wizardMessageRefusal("u1", store)).toEqual({
      status: LIMITER_UNAVAILABLE.status,
      error: LIMITER_UNAVAILABLE.error,
    });
  expect(await wizardMessageRefusal("u1", null)).toBeNull();
});

test("the limit is a positive integer from the environment, or the default", () => {
  expect(wizardMessagesPerDay("15")).toBe(15);
  for (const raw of [undefined, "", "0", "-3", "1.5", "many"])
    expect(wizardMessagesPerDay(raw)).toBe(40);
});
