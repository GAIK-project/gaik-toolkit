import { cookies } from "next/headers";
import { markAskPassword } from "@/lib/ask-password";
import { keycloakSettings, keycloakSignOutUrl } from "@/lib/keycloak";
import { SESSION_COOKIE } from "./session";
import { accountStore } from "./store";

/** End the demo's session; returns where to go to end Keycloak's as well. */
export async function endSession(): Promise<string> {
  const store = await cookies();
  const token = store.get(SESSION_COOKIE)?.value;
  store.delete(SESSION_COOKIE);
  await markAskPassword();
  if (token)
    try {
      await accountStore().endSession(token);
    } catch (error) {
      // The browser has lost the token; the row ends by its time limit.
      console.error(
        "[accounts] session not ended:",
        error instanceof Error ? error.message : "unknown error",
      );
    }
  const settings = keycloakSettings();
  return settings ? keycloakSignOutUrl(settings) : "/sign-in";
}
