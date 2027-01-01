// What a sign-in that came to nothing tells the user, and how it is logged.

/** What the sign-in page says after a GAIK account sign-in came to nothing. */
export function signInProblemMessage(problem: unknown): string | null {
  switch (problem) {
    case "failed":
      return "Sign-in was not completed. Try again.";
    case "unconfirmed":
      return "Confirm your e-mail address first: open the link we sent you, then sign in.";
    case "rejected":
      return "Your access request was not approved.";
    case "unavailable":
      return "Sign-in is not available right now. Try again in a moment.";
  }
  return null;
}

/** One log line for the same, without the address: it is not known here. */
export function logSignInProblem(code: string | undefined): void {
  // The code can come from the address bar.
  const safe = code && /^[\w.-]{1,60}$/.test(code) ? code : "unknown";
  console.warn(`[auth] GAIK account sign-in failed: ${safe}`);
}
