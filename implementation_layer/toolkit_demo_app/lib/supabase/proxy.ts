import { createServerClient } from "@supabase/ssr";
import { NextResponse, type NextRequest } from "next/server";
import { isEmailConfirmed } from "@/lib/api-access";
import { getSignedInUser } from "@/lib/supabase/user";
import { withinTrialWindow } from "@/lib/trial";

// Demo pages are open to look at. Running a demo needs a signed-in, approved
// account, or a pending one within the trial allowance in lib/trial.ts or on the
// user's own model key, and that is enforced on the API requests
// in proxy.ts (see lib/api-access.ts), not by redirecting here. The demo layout
// shows a "View only" notice to visitors who cannot run yet.

// Default route for authenticated users
const DEFAULT_DEMO_ROUTE = "/";

// Auth routes that should redirect logged-in users
const AUTH_ROUTES = ["/sign-in", "/sign-up"];

const BYPASS_AUTH = process.env.BYPASS_AUTH === "true";

function matchesRoute(pathname: string, routes: readonly string[]): boolean {
  return routes.some(
    (route) => pathname === route || pathname.startsWith(`${route}/`),
  );
}

function isAuthRoute(pathname: string): boolean {
  return matchesRoute(pathname, AUTH_ROUTES);
}

export interface SessionCookie {
  name: string;
  value: string;
  options: Parameters<NextResponse["cookies"]["set"]>[2];
}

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
  /**
   * Session cookies Supabase rewrote while reading the user: a refreshed token,
   * or a cleared dead session. The caller sets them on its response.
   */
  cookies: SessionCookie[];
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
  cookies: [],
};

/**
 * Read the requesting user's access state in one shot: logged in, approved or
 * pending (general `status`), and the first Solution Wizard's grant
 * (`wizard_access`). Used by the proxy's API auth gate and its wizard gate.
 * `BYPASS_AUTH` opens everything in dev.
 *
 * An API request skips updateSession, so an expired access token is refreshed
 * here. The refresh spends the refresh token: unless the caller saves the new
 * cookies, the browser's next run reuses the spent token, Supabase ends the
 * session, and a signed-in user is refused with "Sign in to use this feature."
 */
export async function getAccessState(
  request: NextRequest,
): Promise<AccessState> {
  if (BYPASS_AUTH)
    return {
      loggedIn: true,
      approved: true,
      pending: false,
      emailConfirmed: true,
      trialEnded: false,
      userId: null,
      email: null,
      wizardAccess: true,
      cookies: [],
    };

  const supabaseUrl = process.env.NEXT_PUBLIC_SUPABASE_URL;
  const supabaseKey = process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY;
  if (!supabaseUrl || !supabaseKey) return NO_ACCESS;

  const cookies: SessionCookie[] = [];
  const supabase = createServerClient(supabaseUrl, supabaseKey, {
    cookies: {
      getAll() {
        return request.cookies.getAll();
      },
      setAll(cookiesToSet) {
        cookies.push(...cookiesToSet);
      },
    },
  });

  const user = await getSignedInUser(supabase);
  if (!user) return { ...NO_ACCESS, cookies };

  const { data } = await supabase
    .from("access_requests")
    .select("status, wizard_access")
    .eq("user_id", user.id)
    .single();

  return {
    loggedIn: true,
    approved: data?.status === "approved",
    pending: data?.status === "pending",
    emailConfirmed: isEmailConfirmed(user),
    trialEnded:
      data?.status === "pending" && !withinTrialWindow(user.created_at),
    userId: user.id,
    email: user.email?.toLowerCase() ?? null,
    wizardAccess: data?.wizard_access === true,
    cookies,
  };
}

/** Save the session cookies getAccessState rewrote on the response the browser gets. */
export function withSessionCookies<T extends NextResponse>(
  response: T,
  state: AccessState | undefined,
): T {
  for (const { name, value, options } of state?.cookies ?? [])
    response.cookies.set(name, value, options);
  return response;
}

export async function updateSession(request: NextRequest) {
  const supabaseResponse = NextResponse.next({ request });
  const pathname = request.nextUrl.pathname;

  // Skip Supabase entirely in development mode
  if (BYPASS_AUTH) {
    return supabaseResponse;
  }

  // Supabase required for production auth
  const supabaseUrl = process.env.NEXT_PUBLIC_SUPABASE_URL;
  const supabaseKey = process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY;

  if (!supabaseUrl || !supabaseKey) {
    console.warn("Supabase not configured - allowing access");
    return supabaseResponse;
  }

  let response = supabaseResponse;
  const supabase = createServerClient(supabaseUrl, supabaseKey, {
    cookies: {
      getAll() {
        return request.cookies.getAll();
      },
      setAll(cookiesToSet) {
        cookiesToSet.forEach(({ name, value }) =>
          request.cookies.set(name, value),
        );
        response = NextResponse.next({ request });
        cookiesToSet.forEach(({ name, value, options }) =>
          response.cookies.set(name, value, options),
        );
      },
    },
  });

  const user = await getSignedInUser(supabase);

  // Redirect logged-in users with approved access away from auth routes
  if (isAuthRoute(pathname) && user) {
    const { data: accessRequest } = await supabase
      .from("access_requests")
      .select("status")
      .eq("user_id", user.id)
      .single();

    if (accessRequest?.status === "approved") {
      const url = request.nextUrl.clone();
      url.pathname = DEFAULT_DEMO_ROUTE;
      return NextResponse.redirect(url);
    }

    if (accessRequest?.status === "pending") {
      const url = request.nextUrl.clone();
      url.pathname = "/access-pending";
      return NextResponse.redirect(url);
    }
  }

  return response;
}
