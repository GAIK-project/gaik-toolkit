import { cookies } from "next/headers";
import { NextResponse, type NextRequest } from "next/server";
import { SESSION_COOKIE, SESSION_COOKIE_OPTIONS } from "@/lib/accounts/session";
import { accountStore } from "@/lib/accounts/store";
import { clearAskPassword, markAskPassword } from "@/lib/ask-password";
import {
  SignInError,
  UNREACHABLE,
  attemptCookie,
  keycloakSettings,
  keycloakUser,
  readAttempt,
} from "@/lib/keycloak";
import { logSignInProblem } from "@/lib/sign-in-errors";
import { trialEnabled, withinTrialWindow } from "@/lib/trial";

/** GET /api/auth/callback: Keycloak's sign-in comes back here. */
export async function GET(request: NextRequest) {
  const settings = keycloakSettings();
  if (!settings) return to("/sign-in?problem=unavailable");

  const params = request.nextUrl.searchParams;
  const state = params.get("state");
  const store = await cookies();
  const name = attemptCookie(state);
  const attempt = name ? readAttempt(store.get(name)?.value) : null;
  // Used once, whatever comes of it.
  if (name) store.delete({ name, path: "/api/auth" });
  if (!attempt || attempt.state !== state) {
    logSignInProblem("wrong_state");
    return to("/sign-in?problem=failed");
  }
  const code = params.get("code");
  if (!code) {
    // The user pressed cancel, or Keycloak refused the sign-in.
    logSignInProblem(params.get("error") ?? "no_code");
    return to("/sign-in?problem=failed");
  }

  let user;
  try {
    user = await keycloakUser(settings, attempt, code);
  } catch (error) {
    const reason =
      error instanceof SignInError ? error.code : (error as Error)?.name;
    logSignInProblem(reason);
    if (reason === UNREACHABLE) return to("/sign-in?problem=unavailable");
    if (reason !== "unconfirmed") return to("/sign-in?problem=failed");
    await markAskPassword();
    return to("/sign-in?problem=unconfirmed");
  }

  try {
    const account = await accountStore().accountFor(user);
    if (account.status === "rejected") {
      logSignInProblem("access_rejected");
      await markAskPassword();
      return to("/sign-in?problem=rejected");
    }
    // A session already in this browser ends here, its own user's or another's.
    const earlier = store.get(SESSION_COOKIE)?.value;
    if (earlier) await accountStore().endSession(earlier);
    store.set(
      SESSION_COOKIE,
      await accountStore().startSession(account.user_id),
      SESSION_COOKIE_OPTIONS,
    );
    await clearAskPassword();
    return to(
      account.status === "approved" ||
        (trialEnabled() && withinTrialWindow(account.created_at.toISOString()))
        ? "/"
        : "/access-pending",
    );
  } catch (error) {
    console.error(
      "[accounts] sign-in not saved:",
      error instanceof Error ? error.message : "unknown error",
    );
    return to("/sign-in?problem=unavailable");
  }
}

// Relative, so the browser stays on the address it came to.
function to(path: string) {
  return new NextResponse(null, {
    status: 303,
    headers: { "Cache-Control": "no-store", Location: path },
  });
}
