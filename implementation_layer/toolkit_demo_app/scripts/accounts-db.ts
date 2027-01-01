// Make the tables of the demo's accounts database (lib/accounts/schema.sql).
// Safe to run again.
//
//   ACCOUNTS_DATABASE_URL=... bun scripts/accounts-db.ts
import { readFileSync } from "node:fs";
import { accountsPool } from "../lib/accounts/db";

const pool = accountsPool();
await pool.query(
  readFileSync(new URL("../lib/accounts/schema.sql", import.meta.url), "utf8"),
);
console.log("The tables are in place.");
await pool.end();
