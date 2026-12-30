import type { NextRequest, NextResponse } from "next/server";
import { keycloakEnabled } from "@/lib/keycloak";

// How long a sign-in with the GAIK account lasts, the same as in GAIK's Keycloak
// realm: 8 hours without use, 12 hours in all (sessionCounts in lib/keycloak.ts
// checks the second one from the token). Supabase's own sessions do not end, and
// its library keeps the browser's session cookies for over a year, so a cookie
// of its own, renewed on every request, says that the session is in use.

export const ACTIVE_COOKIE = "gaik-session-active";

export const ACTIVE_COOKIE_OPTIONS = {
  httpOnly: true,
  sameSite: "lax",
  secure: process.env.NODE_ENV === "production",
  path: "/",
  maxAge: 60 * 60 * 8,
} as const;

// Not the code verifier of a sign-in that is under way.
const SESSION_COOKIE = /^sb-.+-auth-token(\.\d+)?$/;

const sessionCookies = (request: NextRequest) =>
  request.cookies
    .getAll()
    .map(({ name }) => name)
    .filter((name) => SESSION_COOKIE.test(name));

/**
 * Take a session that has been idle too long off the request, before anything
 * reads it. Returns what to do to the response: renew the mark of a session in
 * use, or drop the cookies of the one that ended.
 */
export function limitIdleSession(
  request: NextRequest,
): (response: NextResponse) => void {
  const names = keycloakEnabled() ? sessionCookies(request) : [];
  if (!names.length) return () => {};
  if (request.cookies.has(ACTIVE_COOKIE))
    return (response) => {
      response.cookies.set(ACTIVE_COOKIE, "1", ACTIVE_COOKIE_OPTIONS);
    };
  for (const name of names) request.cookies.delete(name);
  // A sign-in that just came back sets new ones under the same names.
  if (request.nextUrl.pathname.startsWith("/api/auth/")) return () => {};
  return (response) => {
    for (const name of names) response.cookies.delete(name);
  };
}
