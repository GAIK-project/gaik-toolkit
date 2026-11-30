import { expect, test } from "bun:test";
import {
  type WizardUseStore,
  readWizardTotalCost,
  readWizardUse,
  recordWizardCost,
  recordWizardUse,
  tapWizardCost,
  wizardUseKind,
} from "./wizard-usage";

function memoryStore(): WizardUseStore & {
  data: Map<string, Record<string, string>>;
} {
  const data = new Map<string, Record<string, string>>();
  const row = (key: string) => {
    if (!data.has(key)) data.set(key, {});
    return data.get(key)!;
  };
  return {
    data,
    async hincrby(key, field, increment) {
      row(key)[field] = String(Number(row(key)[field] ?? 0) + increment);
    },
    async hincrbyfloat(key, field, increment) {
      row(key)[field] = String(Number(row(key)[field] ?? 0) + increment);
    },
    async hset(key, fields) {
      Object.assign(row(key), fields);
    },
    async hgetall(key) {
      return data.get(key) ?? null;
    },
  };
}

test("a started session and a sent message are counted, nothing else", () => {
  expect(wizardUseKind("POST", "/api/wizard/start")).toBe("session");
  expect(wizardUseKind("POST", "/api/wizard/message/abc")).toBe("message");
  expect(wizardUseKind("GET", "/api/wizard/files/abc")).toBeNull();
  expect(wizardUseKind("GET", "/api/wizard/download/abc")).toBeNull();
  expect(wizardUseKind("DELETE", "/api/wizard/end/abc")).toBeNull();
  expect(wizardUseKind("POST", "/api/extract")).toBeNull();
});

test("uses add up per user and keep the time of the last one", async () => {
  const store = memoryStore();
  await recordWizardUse(
    "u1",
    "session",
    store,
    new Date("2026-11-16T10:00:00Z"),
  );
  await recordWizardUse(
    "u1",
    "message",
    store,
    new Date("2026-11-16T10:01:00Z"),
  );
  await recordWizardUse(
    "u1",
    "message",
    store,
    new Date("2026-11-16T10:05:00Z"),
  );
  await recordWizardUse(
    "u2",
    "session",
    store,
    new Date("2026-11-16T11:00:00Z"),
  );

  expect(await readWizardUse(["u1", "u2", "u3"], store)).toEqual({
    u1: {
      sessions: 1,
      messages: 2,
      costUsd: 0,
      lastAt: "2026-11-16T10:05:00.000Z",
    },
    u2: {
      sessions: 1,
      messages: 0,
      costUsd: 0,
      lastAt: "2026-11-16T11:00:00.000Z",
    },
    u3: { sessions: 0, messages: 0, costUsd: 0, lastAt: null },
  });
});

test("costs add up per user and in all", async () => {
  const store = memoryStore();
  await recordWizardCost("u1", 0.25, store);
  await recordWizardCost("u1", 0.5, store);
  await recordWizardCost("u2", 1, store);
  for (const none of [0, -1, NaN, Infinity])
    await recordWizardCost("u2", none, store);

  const use = await readWizardUse(["u1", "u2"], store);
  expect(use?.u1.costUsd).toBe(0.75);
  expect(use?.u2.costUsd).toBe(1);
  expect(await readWizardTotalCost(store)).toBe(1.75);
  expect(await readWizardTotalCost(memoryStore())).toBe(0);
  expect(await readWizardTotalCost(null)).toBeNull();
});

test("a reply's cost is read from its events however it is cut, and passes unchanged", async () => {
  const text =
    `event: text_delta\ndata: {"text": "event: cost é"}\n\n` +
    `event: text_delta\ndata: {"text": "${"x".repeat(5000)}"}\n\n` +
    `: keep-alive\n\nevent: cost\ndata: {"usd": 0.5}\n\n` +
    `event: cost\ndata: not json\n\nevent: cost\ndata: {"usd": "9"}\n\n` +
    `event: done\ndata: {"usd": 7}\n\nevent: cost\ndata: {"usd": 0.25}\n\n`;
  const bytes = new TextEncoder().encode(text);
  for (const size of [1, 7, bytes.length]) {
    const costs: number[] = [];
    const source = new ReadableStream<Uint8Array>({
      start(controller) {
        for (let i = 0; i < bytes.length; i += size)
          controller.enqueue(bytes.slice(i, i + size));
        controller.close();
      },
    });
    const out = await new Response(
      tapWizardCost(source, (usd) => costs.push(usd)),
    ).text();
    expect(out).toBe(text);
    expect(costs).toEqual([0.5, 0.25]);
  }
});

test("without a store nothing is counted and the read says so", async () => {
  await recordWizardUse("u1", "session", null);
  expect(await readWizardUse(["u1"], null)).toBeNull();
});

test("a store that fails does not fail the request, and the read says nothing is known", async () => {
  const broken: WizardUseStore = {
    async hincrby() {
      throw new Error("unreachable");
    },
    async hincrbyfloat() {
      throw new Error("unreachable");
    },
    async hset() {
      throw new Error("unreachable");
    },
    async hgetall() {
      throw new Error("unreachable");
    },
  };
  await recordWizardUse("u1", "message", broken);
  await recordWizardCost("u1", 1, broken);
  expect(await readWizardTotalCost(broken)).toBeNull();
  expect(await readWizardUse(["u1"], broken)).toBeNull();
});
