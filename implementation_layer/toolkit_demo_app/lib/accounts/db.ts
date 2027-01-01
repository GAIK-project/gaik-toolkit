import { Pool } from "pg";

// The demo's own database (schema.sql), apart from the API's DATABASE_URL: the
// Postgres agent runs model-written SQL there, and accounts are not its data.

const shared = globalThis as { gaikAccountsPool?: Pool };

export function accountsPool(): Pool {
  if (shared.gaikAccountsPool) return shared.gaikAccountsPool;
  const connectionString = process.env.ACCOUNTS_DATABASE_URL;
  if (!connectionString) throw new Error("ACCOUNTS_DATABASE_URL is not set");
  const pool = new Pool({
    connectionString,
    max: 10,
    connectionTimeoutMillis: 5_000,
    query_timeout: 10_000,
  });
  // An idle connection the database closed; the next query opens a new one.
  pool.on("error", (error) =>
    console.error("[accounts] database connection lost:", error.message),
  );
  return (shared.gaikAccountsPool = pool);
}
