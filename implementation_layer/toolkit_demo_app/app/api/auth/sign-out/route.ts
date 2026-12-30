import { NextResponse } from "next/server";
import { keycloakSettings, keycloakSignOutUrl } from "@/lib/keycloak";
import { createClient } from "@/lib/supabase/server";

export async function POST() {
  const supabase = await createClient();
  await supabase.auth.signOut();
  const keycloak = keycloakSettings();
  return NextResponse.json({
    redirectTo: keycloak ? keycloakSignOutUrl(keycloak) : "/sign-in",
  });
}
