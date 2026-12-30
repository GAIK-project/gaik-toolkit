import { cookies } from "next/headers";
import { NextResponse, type NextRequest } from "next/server";
import { clearAskPassword, markAskPassword } from "@/lib/ask-password";
import { isEmailConfirmed } from "@/lib/api-access";
import { keycloakSettings } from "@/lib/keycloak";
import { ensureAccessRequest } from "@/lib/queries/access-request";
import { ACTIVE_COOKIE, ACTIVE_COOKIE_OPTIONS } from "@/lib/session-limits";
import { logSignInProblem } from "@/lib/sign-in-errors";
import { createClient, createServiceClient } from "@/lib/supabase/server";
import { getSignedInUser } from "@/lib/supabase/user";
import { trialEnabled, withinTrialWindow } from "@/lib/trial";

/** GET /api/auth/callback: Keycloak's sign-in comes back here through Supabase. */
export async function GET(request: NextRequest) {
  if (!keycloakSettings()) return to("/sign-in?problem=unavailable");

  const params = request.nextUrl.searchParams;
  const code = params.get("code");
  if (!code) {
    // The user pressed cancel, or Supabase refused the sign-in.
    const reason = params.get("error_code") ?? params.get("error") ?? "none";
    logSignInProblem(reason);
    return to(
      reason === "provider_email_needs_verification"
        ? "/sign-in?problem=unconfirmed"
        : "/sign-in?problem=failed",
    );
  }

  const supabase = await createClient();
  const { error } = await supabase.auth.exchangeCodeForSession(code);
  if (error) {
    logSignInProblem(error.code);
    return to("/sign-in?problem=failed");
  }
  const user = await getSignedInUser(supabase);
  if (!user) {
    logSignInProblem("session_refused");
    await supabase.auth.signOut({ scope: "local" });
    return to("/sign-in?problem=failed");
  }

  const status = await ensureAccessRequest(createServiceClient(), user);
  if (status === "no_address") {
    logSignInProblem("no_address");
    await supabase.auth.signOut({ scope: "local" });
    await markAskPassword();
    return to("/sign-in?problem=no_address");
  }
  if (status === "rejected") {
    logSignInProblem("access_rejected");
    await supabase.auth.signOut({ scope: "local" });
    await markAskPassword();
    return to("/sign-in?problem=rejected");
  }
  await clearAskPassword();
  (await cookies()).set(ACTIVE_COOKIE, "1", ACTIVE_COOKIE_OPTIONS);
  const canStart =
    status === "approved" ||
    (status === "pending" &&
      trialEnabled() &&
      isEmailConfirmed(user) &&
      withinTrialWindow(user.created_at));
  return to(canStart ? "/" : "/access-pending");
}

// Relative, so the browser stays on the address it came to.
function to(path: string) {
  return new NextResponse(null, {
    status: 303,
    headers: { "Cache-Control": "no-store", Location: path },
  });
}
