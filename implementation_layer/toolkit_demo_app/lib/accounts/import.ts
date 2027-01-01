import type { Pool } from "pg";

// Brings accounts over from an earlier sign-in service: only the listed
// addresses, with their ids, approvals, grants, counts and feedback. The ids
// stay, so what a user has made stays theirs. scripts/import-accounts.ts runs it.

type Row = Record<string, unknown>;

export interface AccountsExport {
  access_requests: Row[];
  feedback: Row[];
}

export interface ImportPlan {
  accounts: Row[];
  feedback: Row[];
  /** Counts of listed addresses that bring no account, by reason. */
  skipped: { missing: number; rejected: number; ambiguous: number };
}

const ACCOUNT_COLUMNS = [
  "user_id",
  "email",
  "full_name",
  "company",
  "use_case",
  "status",
  "reviewed_at",
  "created_at",
  "wizard_access",
  "reports_count",
  "report_tokens_used",
  "last_report_at",
  "report_limit_override",
];
const FEEDBACK_COLUMNS = [
  "user_id",
  "demo_type",
  "rating",
  "comment",
  "created_at",
  "updated_at",
];

const addressOf = (value: unknown) =>
  String(value ?? "")
    .trim()
    .toLowerCase();

export function planImport(
  data: AccountsExport,
  addresses: string[],
): ImportPlan {
  const byAddress = new Map<string, Row[]>();
  for (const row of data.access_requests) {
    const address = addressOf(row.email);
    byAddress.set(address, [...(byAddress.get(address) ?? []), row]);
  }
  const skipped = { missing: 0, rejected: 0, ambiguous: 0 };
  const accounts: Row[] = [];
  for (const address of new Set(addresses.map(addressOf).filter(Boolean))) {
    const rows = byAddress.get(address) ?? [];
    if (!rows.length) skipped.missing += 1;
    else if (rows.length > 1) skipped.ambiguous += 1;
    else if (rows[0]!.status === "rejected") skipped.rejected += 1;
    else accounts.push(rows[0]!);
  }
  const ids = new Set(accounts.map((row) => row.user_id));
  return {
    accounts,
    feedback: data.feedback.filter((row) => ids.has(row.user_id)),
    skipped,
  };
}

/** A column's value in one form, from the export or from the database. */
const plain = (column: string, value: unknown): unknown =>
  value === null || value === undefined
    ? null
    : column.endsWith("_at")
      ? new Date(value as string | Date).getTime()
      : String(value);

/**
 * Write the plan in one transaction and read every row back. Throws, and leaves
 * the database as it was, when anything differs or an address has an account
 * already. Without `keep` the same is done and then taken back: a rehearsal.
 */
export async function runImport(
  pool: Pool,
  plan: ImportPlan,
  keep: boolean,
): Promise<{ accounts: number; feedback: number }> {
  const db = await pool.connect();
  try {
    await db.query("begin");
    const taken = await db.query(
      "select 1 from accounts where lower(email) = any($1) or user_id = any($2)",
      [
        plan.accounts.map((row) => addressOf(row.email)),
        plan.accounts.map((row) => row.user_id),
      ],
    );
    if (taken.rowCount)
      throw new Error(`${taken.rowCount} of the accounts are here already`);

    for (const [table, columns, rows, key] of [
      ["accounts", ACCOUNT_COLUMNS, plan.accounts, ["user_id"]],
      ["feedback", FEEDBACK_COLUMNS, plan.feedback, ["user_id", "demo_type"]],
    ] as const)
      for (const row of rows) {
        const given = columns.filter((c) => row[c] !== undefined);
        await db.query(
          `insert into ${table} (${given.join(", ")})
           values (${given.map((_, i) => `$${i + 1}`).join(", ")})`,
          given.map((c) => row[c]),
        );
        const back = await db.query<Row>(
          `select ${given.join(", ")} from ${table}
           where ${key.map((c, i) => `${c} = $${i + 1}`).join(" and ")}`,
          key.map((c) => row[c]),
        );
        const wrong = given.filter(
          (c) => plain(c, back.rows[0]?.[c]) !== plain(c, row[c]),
        );
        if (back.rowCount !== 1 || wrong.length)
          throw new Error(
            `${table} ${row.user_id}: differs in ${wrong.join(", ")}`,
          );
      }
    await db.query(keep ? "commit" : "rollback");
    return {
      accounts: plan.accounts.length,
      feedback: plan.feedback.length,
    };
  } catch (error) {
    await db.query("rollback").catch(() => {});
    throw error;
  } finally {
    db.release();
  }
}
