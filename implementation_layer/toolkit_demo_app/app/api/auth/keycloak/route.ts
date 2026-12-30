import { NextResponse, type NextRequest } from "next/server";
import { keycloakSettings } from "@/lib/keycloak";
import { logSignInProblem } from "@/lib/sign-in-errors";
import { createClient } from "@/lib/supabase/server";

/**
 * GET /api/auth/keycloak: on to Keycloak's sign-in page, or with ?create=1 to its
 * page for a new account. The page answers with a one-time code to
 * /api/auth/callback; the cookie set here ties the code to this browser.
 */
export async function GET(request: NextRequest) {
  const settings = keycloakSettings();
  if (!settings) return back("unavailable");

  const supabase = await createClient();
  const { data, error } = await supabase.auth.signInWithOAuth({
    provider: "keycloak",
    options: {
      scopes: "openid",
      redirectTo: `${settings.publicUrl}/api/auth/callback`,
      skipBrowserRedirect: true,
      ...(request.nextUrl.searchParams.get("create") === "1"
        ? { queryParams: { prompt: "create" } }
        : {}),
    },
  });
  if (error || !data.url) {
    logSignInProblem(error?.code ?? "no_provider_url");
    return back("unavailable");
  }
  return NextResponse.redirect(data.url, { status: 303, headers: NO_STORE });

  function back(problem: string) {
    return new NextResponse(null, {
      status: 303,
      headers: { ...NO_STORE, Location: `/sign-in?problem=${problem}` },
    });
  }
}

const NO_STORE = { "Cache-Control": "no-store" };
