import { createHash, randomBytes } from "node:crypto";
import { accountsPool } from "@/lib/accounts/db";
import type { Feedback } from "@/lib/types";

export type RequestStatus = "pending" | "approved" | "rejected";

export interface AccountRow {
  user_id: string;
  email: string;
  full_name: string;
  company: string | null;
  use_case: string | null;
  status: RequestStatus;
  created_at: Date;
  wizard_access: boolean;
  reports_count: number;
  report_tokens_used: number;
  last_report_at: Date | null;
  report_limit_override: number | null;
}

/** Who Keycloak says signed in; the address is confirmed (lib/keycloak.ts). */
export interface KeycloakUser {
  sub: string;
  email: string;
  name: string | null;
}

// A sign-in lasts as in GAIK's Keycloak realm: 8 hours without use, 12 in all.
export const SESSION_MAX_S = 60 * 60 * 12;
const LIVE = `started_at > now() - interval '12 hours'
  and seen_at > now() - interval '8 hours'`;

// bigint comes out of the driver as a string; no count here passes 2^53.
const COLUMNS = `a.user_id, a.email, a.full_name, a.company, a.use_case, a.status,
  a.created_at, a.wizard_access, a.reports_count,
  a.report_tokens_used::float8 as report_tokens_used, a.last_report_at,
  a.report_limit_override`;

const hashOf = (token: string) =>
  createHash("sha256").update(token).digest("hex");

const postgres = {
  /**
   * The account of a user who just signed in. In this order: the one tied to
   * this Keycloak user; the one that waits for this address, which is tied now;
   * a new one, pending. An account already tied to another Keycloak user is
   * never given on, since an address can change hands.
   */
  async accountFor(user: KeycloakUser): Promise<AccountRow> {
    const db = accountsPool();
    const known = await db.query<AccountRow>(
      `update accounts a set email = $2 where a.keycloak_sub = $1
       returning ${COLUMNS}`,
      [user.sub, user.email],
    );
    if (known.rows[0]) return known.rows[0];
    const waiting = await db.query<AccountRow>(
      `update accounts a set keycloak_sub = $1, email = $2
       where a.keycloak_sub is null and lower(a.email) = lower($2)
       returning ${COLUMNS}`,
      [user.sub, user.email],
    );
    if (waiting.rows[0]) return waiting.rows[0];
    // Two first sign-ins at once: the second one gets the row of the first.
    const made = await db.query<AccountRow>(
      `insert into accounts as a (keycloak_sub, email, full_name)
       values ($1, $2, $3)
       on conflict (keycloak_sub) do update set email = excluded.email
       returning ${COLUMNS}`,
      [user.sub, user.email, user.name ?? user.email],
    );
    return made.rows[0]!;
  },

  /** A new session; the returned token goes to the browser and nowhere else. */
  async startSession(userId: string): Promise<string> {
    const db = accountsPool();
    await db.query(`delete from sessions where not (${LIVE})`);
    const token = randomBytes(32).toString("base64url");
    await db.query(
      "insert into sessions (token_hash, user_id) values ($1, $2)",
      [hashOf(token), userId],
    );
    return token;
  },

  /** The account of a live session, or null. Marks the session as in use. */
  async sessionAccount(token: string): Promise<AccountRow | null> {
    const db = accountsPool();
    const { rows } = await db.query<AccountRow & { stale: boolean }>(
      `select ${COLUMNS}, s.seen_at < now() - interval '5 minutes' as stale
       from sessions s join accounts a using (user_id)
       where s.token_hash = $1 and ${LIVE}`,
      [hashOf(token)],
    );
    if (!rows[0]) return null;
    const { stale, ...account } = rows[0];
    if (stale)
      await db.query(
        "update sessions set seen_at = now() where token_hash = $1",
        [hashOf(token)],
      );
    return account;
  },

  async endSession(token: string): Promise<void> {
    await accountsPool().query("delete from sessions where token_hash = $1", [
      hashOf(token),
    ]);
  },

  async account(userId: string): Promise<AccountRow | null> {
    const { rows } = await accountsPool().query<AccountRow>(
      `select ${COLUMNS} from accounts a where a.user_id = $1`,
      [userId],
    );
    return rows[0] ?? null;
  },

  async allAccounts(): Promise<AccountRow[]> {
    const { rows } = await accountsPool().query<AccountRow>(
      `select ${COLUMNS} from accounts a order by a.created_at desc`,
    );
    return rows;
  },

  /**
   * The address of the account whose status this changed, or null when it had
   * the status already: two admins approving at once send one e-mail, not two.
   */
  async setStatus(
    userId: string,
    status: "approved" | "rejected",
  ): Promise<string | null> {
    const { rows } = await accountsPool().query<{ email: string }>(
      `update accounts set status = $2, reviewed_at = now()
       where user_id = $1 and status <> $2 returning email`,
      [userId, status],
    );
    return rows[0]?.email ?? null;
  },

  async setWizardAccess(userId: string, value: boolean): Promise<void> {
    await accountsPool().query(
      "update accounts set wizard_access = $2 where user_id = $1",
      [userId, value],
    );
  },

  async setReportLimit(userId: string, value: number | null): Promise<void> {
    await accountsPool().query(
      "update accounts set report_limit_override = $2 where user_id = $1",
      [userId, value],
    );
  },

  async resetReports(userId: string): Promise<void> {
    await accountsPool().query(
      `update accounts set reports_count = 0, report_tokens_used = 0
       where user_id = $1`,
      [userId],
    );
  },

  async addReports(
    userId: string,
    reports: number,
    tokens: number,
  ): Promise<void> {
    await accountsPool().query(
      `update accounts set reports_count = reports_count + $2,
         report_tokens_used = report_tokens_used + $3, last_report_at = now()
       where user_id = $1`,
      [userId, reports, tokens],
    );
  },

  async feedback(userId: string, demoType: string): Promise<Feedback | null> {
    const { rows } = await accountsPool().query<Feedback>(
      "select rating, comment from feedback where user_id = $1 and demo_type = $2",
      [userId, demoType],
    );
    return rows[0] ?? null;
  },

  async saveFeedback(
    userId: string,
    demoType: string,
    rating: number,
    comment: string | null,
  ): Promise<Feedback> {
    const { rows } = await accountsPool().query<Feedback>(
      `insert into feedback (user_id, demo_type, rating, comment)
       values ($1, $2, $3, $4)
       on conflict (user_id, demo_type) do update
         set rating = excluded.rating, comment = excluded.comment,
             updated_at = now()
       returning rating, comment`,
      [userId, demoType, rating, comment],
    );
    return rows[0]!;
  },
};

export type AccountStore = typeof postgres;

let store: AccountStore = postgres;

export const accountStore = (): AccountStore => store;

/** Tests put a store in memory here; null brings the database back. */
export function setAccountStore(other: AccountStore | null): void {
  store = other ?? postgres;
}
