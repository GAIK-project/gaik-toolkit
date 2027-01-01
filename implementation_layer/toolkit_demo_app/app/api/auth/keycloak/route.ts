import { NextResponse, type NextRequest } from "next/server";
import { mustAskPassword } from "@/lib/ask-password";
import {
  ATTEMPT_MAX_AGE_S,
  UNREACHABLE,
  attemptCookie,
  keycloakAnswers,
  keycloakPrompt,
  keycloakSettings,
  keycloakSignInUrl,
  newSignInAttempt,
  writeAttempt,
} from "@/lib/keycloak";
import { logSignInProblem } from "@/lib/sign-in-errors";

/**
 * GET /api/auth/keycloak: on to Keycloak's sign-in page, or with ?create=1 to its
 * page for a new account. The page answers with a one-time code to
 * /api/auth/callback; the cookie set here ties the code to this browser.
 */
export async function GET(request: NextRequest) {
  const settings = keycloakSettings();
  const answers = settings && (await keycloakAnswers(settings));
  if (!settings || !answers) {
    logSignInProblem(settings ? UNREACHABLE : "not_configured");
    return new NextResponse(null, {
      status: 303,
      headers: { ...NO_STORE, Location: "/sign-in?problem=unavailable" },
    });
  }

  const prompt = keycloakPrompt(
    request.nextUrl.searchParams.get("create"),
    await mustAskPassword(),
  );
  const attempt = newSignInAttempt();
  const response = NextResponse.redirect(
    keycloakSignInUrl(settings, attempt, prompt),
    { status: 303, headers: NO_STORE },
  );
  response.cookies.set(attemptCookie(attempt.state)!, writeAttempt(attempt), {
    httpOnly: true,
    sameSite: "lax",
    secure: process.env.NODE_ENV === "production",
    path: "/api/auth",
    maxAge: ATTEMPT_MAX_AGE_S,
  });
  return response;
}

const NO_STORE = { "Cache-Control": "no-store" };
