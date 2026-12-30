import type { SupabaseClient, User } from "@supabase/supabase-js";
import { keycloakEnabled, sessionCounts } from "@/lib/keycloak";

/**
 * The signed-in user, or null. Every server-side check asks here, so all of them
 * follow the same rule on which sessions count (lib/keycloak.ts).
 */
export async function getSignedInUser(
  supabase: Pick<SupabaseClient, "auth">,
): Promise<User | null> {
  const {
    data: { user },
  } = await supabase.auth.getUser();
  if (!user || !keycloakEnabled()) return user;
  // getUser had Supabase check this very token, so its claims can be read.
  const {
    data: { session },
  } = await supabase.auth.getSession();
  return sessionCounts(user, session?.access_token) ? user : null;
}
