import { NextResponse } from "next/server";
import { markAskPassword } from "@/lib/ask-password";
import { keycloakSettings, keycloakSignOutUrl } from "@/lib/keycloak";
import { createClient } from "@/lib/supabase/server";

export async function POST() {
  const supabase = await createClient();
  await supabase.auth.signOut();
  const keycloak = keycloakSettings();
  if (keycloak) await markAskPassword();
  return NextResponse.json({
    redirectTo: keycloak ? keycloakSignOutUrl(keycloak) : "/sign-in",
  });
}
