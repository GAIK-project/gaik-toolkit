import { cache } from "react";
import { cookies } from "next/headers";
import { signedInAccount } from "@/lib/accounts/session";
import type { RequestStatus } from "@/lib/accounts/store";
import type { AccountSource } from "@/lib/account";
import { trialEnabled, withinTrialWindow } from "@/lib/trial";

export interface AccessStatus {
  user: AccountSource["user"];
  isUnlocked: boolean;
  /**
   * Pending approval with a confirmed e-mail address, within the trial's hours
   * after sign-up: may run demos on the daily trial allowance (lib/trial.ts).
   */
  isTrial: boolean;
  /**
   * May run a demo on their own model key: approved, or pending with a
   * confirmed e-mail address (lib/api-access.ts, accessRefusal).
   */
  ownKeyRuns: boolean;
  /**
   * Pending approval and the sign-in e-mail address is not confirmed yet: no
   * run, trial or own key, until it is.
   */
  emailUnconfirmed: boolean;
  /** The per-user grant that runs the first Solution Wizard in the browser (`wizard_access`). */
  wizardAccess: boolean;
  /** The access request's own status, or null without a request (or a user). */
  requestStatus: RequestStatus | null;
  bypassAuth: boolean;
}

export const getUserAccessStatus = cache(async (): Promise<AccessStatus> => {
  const bypassAuth = process.env.BYPASS_AUTH === "true";

  if (bypassAuth) {
    return {
      user: null,
      isUnlocked: true,
      isTrial: false,
      ownKeyRuns: true,
      emailUnconfirmed: false,
      wizardAccess: true,
      requestStatus: "approved",
      bypassAuth: true,
    };
  }

  const account = await signedInAccount(await cookies());

  if (!account) {
    return {
      user: null,
      isUnlocked: false,
      isTrial: false,
      ownKeyRuns: false,
      emailUnconfirmed: false,
      wizardAccess: false,
      requestStatus: null,
      bypassAuth: false,
    };
  }

  const pending = account.status === "pending";
  return {
    user: {
      id: account.user_id,
      email: account.email,
      fullName: account.full_name,
    },
    isUnlocked: account.status === "approved",
    isTrial:
      pending &&
      trialEnabled() &&
      withinTrialWindow(account.created_at.toISOString()),
    ownKeyRuns: account.status === "approved" || pending,
    // Nobody gets a session without a confirmed address (lib/keycloak.ts).
    emailUnconfirmed: false,
    wizardAccess: account.wizard_access,
    requestStatus: account.status,
    bypassAuth: false,
  };
});

/**
 * Whether the visitor can open /solution-wizard. The page offers both wizards
 * and is open to everyone, so this is always true. Running the first wizard in
 * the browser is another matter: that needs `wizardAccess` above, checked on
 * its API in proxy.ts.
 */
export async function getWizardAccess(): Promise<boolean> {
  return true;
}
