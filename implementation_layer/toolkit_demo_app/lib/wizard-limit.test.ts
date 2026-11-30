import { expect, test } from "bun:test";
import { LIMITER_UNAVAILABLE } from "./rate-limit";
import {
  hasNoWizardLimit,
  isOwnKeyMessage,
  wizardMessageRefusal,
  wizardMessagesPerDay,
} from "./wizard-limit";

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

test("only the team's admin account has no limit", () => {
  const saved = process.env.DEMO_USER_NAME;
  try {
    process.env.DEMO_USER_NAME = " Admin@demo.test ";
    expect(hasNoWizardLimit("admin@demo.test")).toBe(true);
    expect(hasNoWizardLimit("someone@demo.test")).toBe(false);
    expect(hasNoWizardLimit(null)).toBe(false);
    process.env.DEMO_USER_NAME = "";
    expect(hasNoWizardLimit("")).toBe(false);
    expect(hasNoWizardLimit(null)).toBe(false);
  } finally {
    if (saved === undefined) delete process.env.DEMO_USER_NAME;
    else process.env.DEMO_USER_NAME = saved;
  }
});

test("a message is on an own key only with that session's exact id", () => {
  const hex = "0123456789abcdef".repeat(2);
  expect(isOwnKeyMessage(`/api/wizard/message/own-${hex}`)).toBe(true);
  for (const path of [
    `/api/wizard/message/${hex}`,
    `/api/wizard/message/own-${hex}/`,
    `/api/wizard/message/own-${hex}/../${hex}`,
    `/api/wizard/message/own-../${hex}`,
    `/api/wizard/message/own-%2f${hex}`,
    `/api/wizard/message/OWN-${hex}`,
    `/x/api/wizard/message/own-${hex}`,
  ])
    expect(isOwnKeyMessage(path)).toBe(false);
});

test("the limit is a positive integer from the environment, or the default", () => {
  expect(wizardMessagesPerDay("15")).toBe(15);
  for (const raw of [undefined, "", "0", "-3", "1.5", "many"])
    expect(wizardMessagesPerDay(raw)).toBe(40);
});
