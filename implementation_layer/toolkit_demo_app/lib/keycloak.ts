import { createHash, randomBytes } from "node:crypto";
import { type JWTPayload, createRemoteJWKSet, errors, jwtVerify } from "jose";
import type { KeycloakUser } from "@/lib/accounts/store";

// Sign-in with the GAIK account, on GAIK's own Keycloak: the authorization code
// flow with PKCE. Keycloak has the passwords; the demo keeps its accounts,
// approvals and sessions in its own database (lib/accounts).
//
//   KEYCLOAK_REALM_URL     the realm's address, https://<host>/realms/<realm>
//   KEYCLOAK_CLIENT_ID     the demo's client, default gaik-demo
//   KEYCLOAK_CLIENT_SECRET its secret
//   DEMO_PUBLIC_URL        the demo's own address, https://<host>: behind the
//                          router the server does not know it
//
// docs/AUTH_FLOW.md has the setup.

type Env = Record<string, string | undefined>;

export interface KeycloakSettings {
  realmUrl: string;
  clientId: string;
  clientSecret: string;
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

/** The settings, or null when one is missing or wrong: nobody can sign in then. */
export function keycloakSettings(
  env: Env = process.env,
): KeycloakSettings | null {
  const realmUrl = address(env.KEYCLOAK_REALM_URL);
  const publicUrl = address(env.DEMO_PUBLIC_URL);
  const clientSecret = env.KEYCLOAK_CLIENT_SECRET?.trim();
  if (!realmUrl || !publicUrl || !clientSecret) return null;
  return {
    realmUrl,
    publicUrl,
    clientSecret,
    clientId: env.KEYCLOAK_CLIENT_ID?.trim() || "gaik-demo",
  };
}

const endpoint = (settings: KeycloakSettings, name: string) =>
  `${settings.realmUrl}/protocol/openid-connect/${name}`;

const callbackUrl = (settings: KeycloakSettings) =>
  `${settings.publicUrl}/api/auth/callback`;

/**
 * Where signing out goes, so it ends the Keycloak session as well and with it
 * the way into the other GAIK applications on the same computer.
 */
export function keycloakSignOutUrl(settings: KeycloakSettings): string {
  const url = new URL(endpoint(settings, "logout"));
  url.searchParams.set("client_id", settings.clientId);
  url.searchParams.set(
    "post_logout_redirect_uri",
    `${settings.publicUrl}/sign-in`,
  );
  return url.href;
}

/**
 * The page Keycloak opens: the one for a new account, the sign-in that asks for
 * the password even when the Keycloak session is still open, or by default the
 * sign-in that lets such a session in.
 */
export function keycloakPrompt(
  create: string | null,
  askPassword: boolean,
): "create" | "login" | undefined {
  if (create === "1") return "create";
  return askPassword ? "login" : undefined;
}

/** What the browser keeps, in a cookie, while its user is on Keycloak's page. */
export interface SignInAttempt {
  state: string;
  nonce: string;
  verifier: string;
}

export function newSignInAttempt(): SignInAttempt {
  const random = () => randomBytes(32).toString("base64url");
  return { state: random(), nonce: random(), verifier: random() };
}

// One cookie per attempt, so a second tab does not spoil the first one's sign-in.
const ATTEMPT_COOKIE = "gaik-sign-in-";
export const ATTEMPT_MAX_AGE_S = 60 * 30;

/** The cookie's name for a state from the address bar, or null for any other text. */
export function attemptCookie(state: string | null): string | null {
  return state && /^[\w-]{43}$/.test(state)
    ? ATTEMPT_COOKIE + state.slice(0, 16)
    : null;
}

export function readAttempt(value: string | undefined): SignInAttempt | null {
  const [state, nonce, verifier] = value?.split(".") ?? [];
  return state && nonce && verifier ? { state, nonce, verifier } : null;
}

export const writeAttempt = ({ state, nonce, verifier }: SignInAttempt) =>
  [state, nonce, verifier].join(".");

export function keycloakSignInUrl(
  settings: KeycloakSettings,
  attempt: SignInAttempt,
  prompt?: "create" | "login",
): string {
  const url = new URL(endpoint(settings, "auth"));
  url.search = new URLSearchParams({
    client_id: settings.clientId,
    redirect_uri: callbackUrl(settings),
    response_type: "code",
    scope: "openid email profile",
    state: attempt.state,
    nonce: attempt.nonce,
    code_challenge: createHash("sha256")
      .update(attempt.verifier)
      .digest("base64url"),
    code_challenge_method: "S256",
    ...(prompt ? { prompt } : {}),
  }).toString();
  return url.href;
}

/** A sign-in that came to nothing; `code` is for the log and says no more. */
export class SignInError extends Error {
  constructor(readonly code: string) {
    super(code);
  }
}

/** The code of a sign-in that failed because Keycloak did not answer. */
export const UNREACHABLE = "keycloak_unreachable";

/** Whether Keycloak answers, asked before the browser is sent there. */
export async function keycloakAnswers(
  settings: KeycloakSettings,
): Promise<boolean> {
  try {
    const response = await fetch(settings.realmUrl, {
      redirect: "error",
      signal: AbortSignal.timeout(5_000),
    });
    await response.body?.cancel();
    return response.ok;
  } catch {
    return false;
  }
}

/** The user in a checked ID token. Without a confirmed address there is none. */
export function userOf(claims: JWTPayload): KeycloakUser {
  const { sub, email, email_verified: confirmed, name } = claims;
  if (!sub) throw new SignInError("no_subject");
  if (typeof email !== "string" || !email.trim() || confirmed !== true)
    throw new SignInError("unconfirmed");
  return {
    sub,
    email: email.trim().toLowerCase(),
    name: typeof name === "string" && name.trim() ? name.trim() : null,
  };
}

const keySets = new Map<string, ReturnType<typeof createRemoteJWKSet>>();

/** Trade the code for the ID token, check it and return its user. */
export async function keycloakUser(
  settings: KeycloakSettings,
  attempt: SignInAttempt,
  code: string,
): Promise<KeycloakUser> {
  const response = await fetch(endpoint(settings, "token"), {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      grant_type: "authorization_code",
      client_id: settings.clientId,
      client_secret: settings.clientSecret,
      redirect_uri: callbackUrl(settings),
      code_verifier: attempt.verifier,
      code,
    }),
    redirect: "error",
    signal: AbortSignal.timeout(10_000),
  }).catch(() => {
    throw new SignInError(UNREACHABLE);
  });
  if (response.status >= 500) throw new SignInError(UNREACHABLE);
  if (!response.ok) throw new SignInError(`token_${response.status}`);
  const { id_token: idToken } = (await response.json()) as {
    id_token?: unknown;
  };
  if (typeof idToken !== "string") throw new SignInError("no_id_token");

  const certs = endpoint(settings, "certs");
  let keys = keySets.get(certs);
  if (!keys) keySets.set(certs, (keys = createRemoteJWKSet(new URL(certs))));
  const { payload } = await jwtVerify(idToken, keys, {
    issuer: settings.realmUrl,
    audience: settings.clientId,
    algorithms: ["RS256", "PS256", "ES256"],
    requiredClaims: ["exp", "iat", "sub"],
  }).catch((error: unknown) => {
    // Anything but a verdict on the token: the keys could not be fetched.
    if (
      error instanceof errors.JWKSTimeout ||
      !(error instanceof errors.JOSEError)
    )
      throw new SignInError(UNREACHABLE);
    throw error;
  });
  if (payload.nonce !== attempt.nonce) throw new SignInError("wrong_nonce");
  if (payload.azp !== undefined && payload.azp !== settings.clientId)
    throw new SignInError("wrong_party");
  return userOf(payload);
}
