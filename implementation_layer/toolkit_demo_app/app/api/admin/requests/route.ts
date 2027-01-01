import { NextResponse } from "next/server";
import { type AccountRow, accountStore } from "@/lib/accounts/store";
import { isAdminAuthenticated } from "@/lib/admin/session";
import { readWizardUse } from "@/lib/wizard-usage";

/**
 * GET /api/admin/requests - Get all accounts (admin only)
 *
 * A row that holds the first wizard's grant also carries `wizard_use`: the
 * sessions and messages counted for that user (lib/wizard-usage.ts), or null
 * when nothing is counted.
 */
export async function GET() {
  if (!(await isAdminAuthenticated())) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  let rows: AccountRow[];
  try {
    rows = await accountStore().allAccounts();
  } catch (error) {
    console.error(
      "Failed to fetch access requests:",
      error instanceof Error ? error.message : error,
    );
    return NextResponse.json(
      { error: "Failed to fetch access requests" },
      { status: 500 },
    );
  }

  const use = await readWizardUse(
    rows.filter((row) => row.wizard_access).map((row) => row.user_id),
  );
  return NextResponse.json(
    rows.map((row) => ({
      ...row,
      id: row.user_id,
      wizard_use: use?.[row.user_id] ?? null,
    })),
  );
}
