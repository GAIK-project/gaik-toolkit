// Bring accounts over from an earlier sign-in service (lib/accounts/import.ts).
//
//   ACCOUNTS_DATABASE_URL=... bun scripts/import-accounts.ts <export.json> <addresses.txt> [--write]
//
// export.json: {"access_requests": [...], "feedback": [...]}, the rows as they
// were. addresses.txt: one e-mail address a line, the accounts to bring. Without
// --write it does everything and takes it back. It prints counts, no addresses.
// Both files hold personal data: keep them out of the repository and delete them
// when the move is accepted.
import { readFileSync } from "node:fs";
import { accountsPool } from "../lib/accounts/db";
import {
  type AccountsExport,
  planImport,
  runImport,
} from "../lib/accounts/import";

const args = process.argv.slice(2);
const write = args.includes("--write");
const [exportFile, listFile] = args.filter((a) => a !== "--write");
if (!exportFile || !listFile) {
  console.error(
    "Usage: bun scripts/import-accounts.ts <export.json> <addresses.txt> [--write]",
  );
  process.exit(2);
}
const data = JSON.parse(readFileSync(exportFile, "utf8")) as AccountsExport;
const addresses = readFileSync(listFile, "utf8").split(/\r?\n/);
const plan = planImport(data, addresses);
const count = (status: string) =>
  plan.accounts.filter((row) => row.status === status).length;
console.log(
  `To bring: ${plan.accounts.length} accounts (${count("approved")} approved, ` +
    `${count("pending")} pending), ${plan.feedback.length} feedback rows.`,
);
console.log(
  `Not brought: ${plan.skipped.missing} addresses without an account, ` +
    `${plan.skipped.rejected} rejected, ${plan.skipped.ambiguous} with several accounts.`,
);
const pool = accountsPool();
try {
  const done = await runImport(pool, plan, write);
  console.log(
    write
      ? `Written and read back: ${done.accounts} accounts, ${done.feedback} feedback rows.`
      : "Rehearsal passed; nothing was written. Add --write to write.",
  );
} catch (error) {
  console.error("Nothing was written:", (error as Error).message);
  process.exitCode = 1;
}
await pool.end();
