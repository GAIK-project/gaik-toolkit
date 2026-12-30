// Sign-in with the GAIK account, on GAIK's own Keycloak. Supabase keeps the
// demo's accounts, approvals and results and takes Keycloak as a sign-in
// provider, so a user who signs in with the same confirmed e-mail address keeps
// the account they had.
//
//   KEYCLOAK_REALM_URL  the realm's address, https://<host>/realms/<realm>.
//                       Set: Keycloak is the only way in. Unset: the demo's own
//                       e-mail and password form, as before.
//   KEYCLOAK_CLIENT_ID  the client Supabase signs in with, default gaik-demo.
//   DEMO_PUBLIC_URL     the demo's own address, https://<host>. Needed with
//                       KEYCLOAK_REALM_URL: behind the router the server does
//                       not know it.
//
// Read at run time, so the change to Keycloak and back is an `oc set env`.
// docs/AUTH_FLOW.md has the settings on Supabase's and Keycloak's side.

type Env = Record<string, string | undefined>;

export interface KeycloakSettings {
  realmUrl: string;
  clientId: string;
  publicUrl: string;
}

/** An https address without its last slash; http only on this computer. */
function address(value: string | undefined): string | null {
  try {
    const url = new URL(value?.trim() ?? "");
    const local = ["localhost", "127.0.0.1"].includes(url.hostname);
    if (url.protocol !== "https:" && !(url.protocol === "http:" && local))
      return null;
    if (url.username || url.search || url.hash) return null;
    return url.href.replace(/\/+$/, "");
  } catch {
    return null;
  }
}

/** Whether Keycloak is the way in, also when its settings are wrong. */
export function keycloakEnabled(env: Env = process.env): boolean {
  return !!env.KEYCLOAK_REALM_URL?.trim();
}

/** The settings, or null when Keycloak is off or a setting is missing or wrong. */
export function keycloakSettings(
  env: Env = process.env,
): KeycloakSettings | null {
  const realmUrl = address(env.KEYCLOAK_REALM_URL);
  const publicUrl = address(env.DEMO_PUBLIC_URL);
  if (!realmUrl || !publicUrl) return null;
  return {
    realmUrl,
    publicUrl,
    clientId: env.KEYCLOAK_CLIENT_ID?.trim() || "gaik-demo",
  };
}

/**
 * Where signing out goes, so it ends the Keycloak session as well and with it
 * the way into the other GAIK applications on the same computer.
 */
export function keycloakSignOutUrl(settings: KeycloakSettings): string {
  const url = new URL(`${settings.realmUrl}/protocol/openid-connect/logout`);
  url.searchParams.set("client_id", settings.clientId);
  url.searchParams.set(
    "post_logout_redirect_uri",
    `${settings.publicUrl}/sign-in`,
  );
  return url.href;
}

/**
 * The page Keycloak opens: the one for a new account, or the sign-in, which then
 * asks for the password even when the Keycloak session is still open. It stays
 * open when the user leaves Keycloak's question at sign-out unanswered, and the
 * next person at the same computer would get in with it.
 */
export function keycloakPrompt(create: string | null): "create" | "login" {
  return create === "1" ? "create" : "login";
}

/** How the access token's session began (its `amr` claim): "password", "oauth", ... */
export function sessionMethods(accessToken: string | undefined): string[] {
  try {
    const payload = JSON.parse(
      Buffer.from(accessToken!.split(".")[1], "base64url").toString("utf8"),
    ) as { amr?: unknown };
    if (!Array.isArray(payload.amr)) return [];
    return payload.amr
      .map((entry) =>
        typeof entry === "string"
          ? entry
          : (entry as { method?: unknown } | null)?.method,
      )
      .filter((method): method is string => typeof method === "string");
  } catch {
    return [];
  }
}

/**
 * Whether a session counts. With Keycloak on, only one that began with a
 * Keycloak sign-in does: a session from before the change, or one made with the
 * old password straight against Supabase, does not.
 */
export function sessionCounts(
  user: { identities?: { provider: string }[] | null },
  accessToken: string | undefined,
  env: Env = process.env,
): boolean {
  if (!keycloakEnabled(env)) return true;
  return (
    !!user.identities?.some(({ provider }) => provider === "keycloak") &&
    sessionMethods(accessToken).includes("oauth")
  );
}
