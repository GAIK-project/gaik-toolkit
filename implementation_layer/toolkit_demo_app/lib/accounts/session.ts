import { type AccountRow, SESSION_MAX_S, accountStore } from "./store";

export const SESSION_COOKIE = "gaik-session";

/** The cookie lasts as long as a session can; the store ends one left unused. */
export const SESSION_COOKIE_OPTIONS = {
  httpOnly: true,
  sameSite: "lax",
  secure: process.env.NODE_ENV === "production",
  path: "/",
  maxAge: SESSION_MAX_S,
} as const;

/**
 * The signed-in user's account, or null. Every server-side check asks here. When
 * the database does not answer, nobody is signed in: the pages stay open to read
 * and every run is refused.
 */
export async function signedInAccount(cookies: {
  get(name: string): { value: string } | undefined;
}): Promise<AccountRow | null> {
  const token = cookies.get(SESSION_COOKIE)?.value;
  if (!token) return null;
  try {
    return await accountStore().sessionAccount(token);
  } catch (error) {
    console.error(
      "[accounts] session not read:",
      error instanceof Error ? error.message : "unknown error",
    );
    return null;
  }
}
