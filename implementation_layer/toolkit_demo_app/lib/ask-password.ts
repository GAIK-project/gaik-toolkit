import { cookies } from "next/headers";

// Keycloak's own session stays open when the user leaves its question at
// sign-out unanswered, and the next person at the same computer would get in
// with it. This mark in the browser makes the next sign-in ask for the password.
// Without it a user who is already signed in to another GAIK application comes
// straight in.
const NAME = "gaik-ask-password";

/** After signing out, or after an account that was not let in. */
export async function markAskPassword(): Promise<void> {
  (await cookies()).set(NAME, "1", {
    httpOnly: true,
    sameSite: "lax",
    secure: process.env.NODE_ENV === "production",
    path: "/",
    maxAge: 60 * 60 * 24 * 30,
  });
}

export async function mustAskPassword(): Promise<boolean> {
  return (await cookies()).has(NAME);
}

/** After a sign-in that went through. */
export async function clearAskPassword(): Promise<void> {
  (await cookies()).delete(NAME);
}
