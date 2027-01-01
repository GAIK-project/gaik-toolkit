import { NextResponse, type NextRequest } from "next/server";
import { withinTrialWindow } from "@/lib/trial";
import { signedInAccount } from "./session";

// Demo pages are open to look at. Running a demo needs a signed-in, approved
// account, or a pending one within the trial allowance in lib/trial.ts or on the
// user's own model key, and that is enforced on the API requests
// in proxy.ts (see lib/api-access.ts), not by redirecting here. The demo layout
// shows a "View only" notice to visitors who cannot run yet.

const AUTH_ROUTES = ["/sign-in", "/sign-up"];

const BYPASS_AUTH = process.env.BYPASS_AUTH === "true";

export interface AccessState {
  loggedIn: boolean;
  approved: boolean;
  /** Signed up and waiting for approval: may run demos on a trial allowance (lib/trial.ts). */
  pending: boolean;
  /** The sign-in e-mail address is confirmed; a pending user's runs need it. */
  emailConfirmed: boolean;
  /** Pending, and the trial's hours since sign-up have passed (lib/trial.ts). */
  trialEnded: boolean;
  userId: string | null;
  /** Lowercased sign-in email, for the model tier (lib/model-tier.ts). */
  email: string | null;
  /** The per-user grant for the first Solution Wizard (`wizard_access`). */
  wizardAccess: boolean;
}

const NO_ACCESS: AccessState = {
  loggedIn: false,
  approved: false,
  pending: false,
  emailConfirmed: false,
  trialEnded: false,
  userId: null,
  email: null,
  wizardAccess: false,
};

/**
 * Read the requesting user's access state in one shot: logged in, approved or
 * pending (general `status`), and the first Solution Wizard's grant
 * (`wizard_access`). Used by the proxy's API auth gate and its wizard gate.
 * `BYPASS_AUTH` opens everything in dev.
 */
export async function getAccessState(
  request: NextRequest,
): Promise<AccessState> {
  if (BYPASS_AUTH)
    return {
      ...NO_ACCESS,
      loggedIn: true,
      approved: true,
      emailConfirmed: true,
      wizardAccess: true,
    };

  const account = await signedInAccount(request.cookies);
  if (!account) return NO_ACCESS;
  const pending = account.status === "pending";
  return {
    loggedIn: true,
    approved: account.status === "approved",
    pending,
    // Nobody gets a session without it (lib/keycloak.ts, userOf).
    emailConfirmed: true,
    trialEnded: pending && !withinTrialWindow(account.created_at.toISOString()),
    userId: account.user_id,
    email: account.email.toLowerCase(),
    wizardAccess: account.wizard_access,
  };
}

/** A signed-in user has no use for the sign-in pages: on to the demo. */
export async function pageResponse(
  request: NextRequest,
): Promise<NextResponse> {
  const { pathname } = request.nextUrl;
  const next = NextResponse.next({ request });
  if (
    BYPASS_AUTH ||
    !AUTH_ROUTES.some((r) => pathname === r || pathname.startsWith(`${r}/`))
  )
    return next;
  const account = await signedInAccount(request.cookies);
  if (!account || account.status === "rejected") return next;
  const url = request.nextUrl.clone();
  url.pathname = account.status === "approved" ? "/" : "/access-pending";
  return NextResponse.redirect(url);
}
