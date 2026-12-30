import type { SupabaseClient, User } from "@supabase/supabase-js";

export type RequestStatus = "pending" | "approved" | "rejected";

/**
 * The status of a user's access request, made as pending when there is none: a
 * new account comes from Keycloak, which knows nothing of the demo's requests.
 * An existing one is never changed here. Null when it can be neither read nor
 * made; the user then waits, as after a sign-up whose request failed.
 * "no_address" for an account without an e-mail address: Supabase makes one when
 * the address was not confirmed in Keycloak, and an approval would mean nothing.
 */
export async function ensureAccessRequest(
  service: Pick<SupabaseClient, "from">,
  user: Pick<User, "id" | "email" | "user_metadata">,
): Promise<RequestStatus | "no_address" | null> {
  if (!user.email) return "no_address";

  const { data, error } = await service
    .from("access_requests")
    .select("status")
    .eq("user_id", user.id)
    .limit(1);
  if (error) {
    console.error("[auth] access request not read:", error.code);
    return null;
  }
  if (data?.[0]) return data[0].status as RequestStatus;

  const name: unknown = user.user_metadata?.full_name;
  const { error: failed } = await service.from("access_requests").insert({
    user_id: user.id,
    email: user.email,
    full_name:
      typeof name === "string" && name.trim() ? name.trim() : user.email,
    status: "pending",
  });
  if (failed) {
    console.error("[auth] access request not made:", failed.code);
    return null;
  }
  return "pending";
}
