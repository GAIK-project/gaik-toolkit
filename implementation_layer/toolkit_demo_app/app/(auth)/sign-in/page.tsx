import Link from "next/link";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { keycloakEnabled } from "@/lib/keycloak";
import { signInProblemMessage } from "@/lib/sign-in-errors";
import { AuthShell } from "../components/auth-shell";
import { PasswordSignIn } from "../components/password-sign-in";

export default async function SignInPage({
  searchParams,
}: {
  searchParams: Promise<{ problem?: string | string[] }>;
}) {
  const problem = signInProblemMessage((await searchParams).problem);
  if (!keycloakEnabled()) return <PasswordSignIn />;

  return (
    <AuthShell
      title="Welcome back"
      description="Sign in with your GAIK account to run the demos."
      footer={
        <>
          New here?{" "}
          <Link href="/sign-up" className="text-white hover:underline">
            Create an account
          </Link>
        </>
      }
    >
      <div className="space-y-5">
        {problem && (
          <Alert variant="destructive">
            <AlertDescription>{problem}</AlertDescription>
          </Alert>
        )}
        <Button asChild className="w-full">
          {/* A plain link: the route sets a cookie, so it must not be prefetched. */}
          <a href="/api/auth/keycloak">Sign in</a>
        </Button>
        <p className="text-muted-foreground text-center text-xs">
          First time here since sign-in changed? Set a new password with the
          link we e-mailed you, or pick &quot;Forgot password?&quot; on the next
          page. Your account and approval are the same as before.
        </p>
      </div>
    </AuthShell>
  );
}
