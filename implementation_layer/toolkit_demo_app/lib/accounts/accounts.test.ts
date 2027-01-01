import { afterAll, beforeAll, beforeEach, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { Pool } from "pg";
import { planImport, runImport } from "./import";
import { accountStore } from "./store";

const row = (n: number, more: Record<string, unknown> = {}) => ({
  id: crypto.randomUUID(),
  user_id: `00000000-0000-4000-8000-00000000000${n}`,
  email: `user${n}@example.org`,
  full_name: `User ${n}`,
  company: null,
  use_case: null,
  status: "approved",
  reviewed_at: null,
  created_at: "2026-10-01T08:00:00.123456+00:00",
  wizard_access: false,
  reports_count: 0,
  report_tokens_used: 0,
  last_report_at: null,
  report_limit_override: null,
  ...more,
});

test("only the listed addresses are brought, each once", () => {
  const data = {
    access_requests: [
      row(1, { email: "User1@Example.org" }),
      row(2, { status: "pending" }),
      row(3, { status: "rejected" }),
      row(4),
      row(5, { email: "twice@example.org" }),
      row(6, { email: "Twice@example.org" }),
    ],
    feedback: [1, 4].map((n) => ({ user_id: row(n).user_id })),
  };
  const plan = planImport(data, [
    " user1@example.org",
    "USER1@example.org",
    "user2@example.org",
    "user3@example.org",
    "twice@example.org",
    "nobody@example.org",
    "",
  ]);
  expect(plan.accounts.map((a) => a.user_id)).toEqual([
    row(1).user_id,
    row(2).user_id,
  ]);
  expect(plan.feedback).toEqual([{ user_id: row(1).user_id }]);
  expect(plan.skipped).toEqual({ missing: 1, rejected: 1, ambiguous: 1 });
});

// The queries run against a real Postgres: the tables are emptied, so the
// database must be one made for this.
const url = process.env.ACCOUNTS_TEST_DATABASE_URL;
const savedUrl = process.env.ACCOUNTS_DATABASE_URL;
let db: Pool;

beforeAll(async () => {
  if (!url) return;
  process.env.ACCOUNTS_DATABASE_URL = url;
  db = new Pool({ connectionString: url });
  const schema = readFileSync("lib/accounts/schema.sql", "utf8");
  await db.query(schema);
  await db.query(schema); // safe to run again
});
beforeEach(async () => {
  if (url) await db.query("truncate accounts cascade");
});
afterAll(async () => {
  if (!url) return;
  await db.end();
  if (savedUrl === undefined) delete process.env.ACCOUNTS_DATABASE_URL;
  else process.env.ACCOUNTS_DATABASE_URL = savedUrl;
});

const withDb = test.skipIf(!url);
const ava = { sub: "k-ava", email: "user1@example.org", name: "Ava" };
const bring = (rows = [row(1)], feedback: Record<string, unknown>[] = []) =>
  runImport(
    db,
    planImport(
      { access_requests: rows, feedback },
      rows.map((r) => r.email),
    ),
    true,
  );

withDb(
  "a brought account keeps its id, approval, grants and counts",
  async () => {
    await bring([
      row(1, {
        email: "User1@Example.org",
        wizard_access: true,
        reports_count: 3,
        report_tokens_used: 4_000_000_000,
        report_limit_override: 50,
      }),
    ]);
    const account = await accountStore().accountFor(ava);
    expect(account).toMatchObject({
      user_id: row(1).user_id,
      status: "approved",
      wizard_access: true,
      reports_count: 3,
      report_tokens_used: 4_000_000_000,
      report_limit_override: 50,
      full_name: "User 1",
    });
    // Tied from now on: the address may change, the account stays.
    const later = await accountStore().accountFor({ ...ava, email: "n@x.org" });
    expect(later).toMatchObject({ user_id: row(1).user_id, email: "n@x.org" });
  },
);

withDb("a tied account is not given to another Keycloak user", async () => {
  await bring();
  await accountStore().accountFor(ava);
  const other = await accountStore().accountFor({ ...ava, sub: "k-other" });
  expect(other.user_id).not.toBe(row(1).user_id);
  expect(other.status).toBe("pending");
});

withDb("a new account is pending, and made once", async () => {
  const both = await Promise.all([
    accountStore().accountFor(ava),
    accountStore().accountFor(ava),
  ]);
  expect(both[0].user_id).toBe(both[1].user_id);
  expect(both[0]).toMatchObject({ status: "pending", wizard_access: false });
  expect(await accountStore().allAccounts()).toHaveLength(1);
});

withDb(
  "a session ends at sign-out, 8 hours unused and 12 hours old",
  async () => {
    const store = accountStore();
    const { user_id } = await store.accountFor(ava);
    const start = () => store.startSession(user_id);
    const token = await start();
    expect((await store.sessionAccount(token))?.user_id).toBe(user_id);
    expect(await store.sessionAccount("another")).toBeNull();
    // The table alone opens no session.
    const { rows } = await db.query("select token_hash from sessions");
    expect(rows[0].token_hash).not.toBe(token);
    expect(await store.sessionAccount(rows[0].token_hash)).toBeNull();

    const age = (column: string, hours: number) =>
      db.query(
        `update sessions set ${column} = now() - make_interval(mins => $1)`,
        [hours * 60],
      );
    await age("seen_at", 7.9);
    expect(await store.sessionAccount(token)).not.toBeNull();
    // That use counts: the 8 hours start again.
    const seen = await db.query(
      "select seen_at > now() - interval '1 minute' as now from sessions",
    );
    expect(seen.rows[0].now).toBe(true);
    await age("seen_at", 8.1);
    expect(await store.sessionAccount(token)).toBeNull();
    await age("seen_at", 0);
    await age("started_at", 12.1);
    expect(await store.sessionAccount(token)).toBeNull();

    const next = await start(); // clears the ended one
    expect((await db.query("select 1 from sessions")).rowCount).toBe(1);
    await store.endSession(next);
    expect(await store.sessionAccount(next)).toBeNull();
  },
);

withDb("an approval and a rejection reach a session at once", async () => {
  const store = accountStore();
  const { user_id } = await store.accountFor(ava);
  const token = await store.startSession(user_id);
  expect(await store.setStatus(user_id, "approved")).toBe(ava.email);
  expect(await store.setStatus(user_id, "approved")).toBeNull();
  expect((await store.sessionAccount(token))?.status).toBe("approved");
  await store.setStatus(user_id, "rejected");
  expect((await store.sessionAccount(token))?.status).toBe("rejected");
});

withDb("reports add up, also at the same time, and are reset", async () => {
  const store = accountStore();
  const { user_id } = await store.accountFor(ava);
  await Promise.all([1, 2, 3].map(() => store.addReports(user_id, 1, 100)));
  expect(await store.account(user_id)).toMatchObject({
    reports_count: 3,
    report_tokens_used: 300,
  });
  await store.resetReports(user_id);
  await store.setReportLimit(user_id, 7);
  await store.setWizardAccess(user_id, true);
  expect(await store.account(user_id)).toMatchObject({
    reports_count: 0,
    report_tokens_used: 0,
    report_limit_override: 7,
    wizard_access: true,
  });
});

withDb("feedback is the user's own, one row a demo", async () => {
  const store = accountStore();
  const a = await store.accountFor(ava);
  const b = await store.accountFor({ ...ava, sub: "k-b", email: "b@x.org" });
  await store.saveFeedback(a.user_id, "parser", 2, "slow");
  expect(await store.saveFeedback(a.user_id, "parser", 5, null)).toEqual({
    rating: 5,
    comment: null,
  });
  expect(await store.feedback(a.user_id, "parser")).toMatchObject({
    rating: 5,
  });
  expect(await store.feedback(b.user_id, "parser")).toBeNull();
});

withDb(
  "a rehearsal writes nothing, and a second import is refused",
  async () => {
    const data = {
      access_requests: [row(1), row(2)],
      feedback: [
        {
          id: crypto.randomUUID(),
          user_id: row(1).user_id,
          demo_type: "parser",
          rating: 4,
          comment: "2026-01-01T is a comment",
          created_at: "2026-11-01T00:00:00+00:00",
          updated_at: "2026-11-02T00:00:00+00:00",
        },
      ],
    };
    const plan = planImport(data, [row(1).email, row(2).email]);
    await runImport(db, plan, false);
    expect(await accountStore().allAccounts()).toHaveLength(0);
    expect(await runImport(db, plan, true)).toEqual({
      accounts: 2,
      feedback: 1,
    });
    await expect(runImport(db, plan, true)).rejects.toThrow("here already");

    // One bad row, and none of them is written.
    await db.query("truncate accounts cascade");
    const bad = planImport(
      { ...data, access_requests: [row(1), row(2, { status: "unknown" })] },
      [row(1).email, row(2).email],
    );
    await expect(runImport(db, bad, true)).rejects.toThrow();
    expect(await accountStore().allAccounts()).toHaveLength(0);
  },
);
