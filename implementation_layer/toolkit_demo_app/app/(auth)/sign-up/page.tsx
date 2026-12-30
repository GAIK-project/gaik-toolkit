import Link from "next/link";
import { Button } from "@/components/ui/button";
import { keycloakEnabled } from "@/lib/keycloak";
import { AuthShell } from "../components/auth-shell";
import { PasswordSignUp } from "../components/password-sign-up";
import { PrivacyDialog } from "../components/privacy-dialog";

export default function SignUpPage() {
  if (!keycloakEnabled()) return <PasswordSignUp />;

  return (
    <AuthShell
      title="Create an account"
      description="Confirm your e-mail address, and you can try the demos right away, within a daily limit."
      footer={
        <>
          Already have an account?{" "}
          <Link href="/sign-in" className="text-white hover:underline">
            Sign in
          </Link>
        </>
      }
    >
      <div className="space-y-5">
        <Button asChild className="w-full">
          {/* A plain link: the route sets a cookie, so it must not be prefetched. */}
          <a href="/api/auth/keycloak?create=1">Create an account</a>
        </Button>
        <p className="text-muted-foreground text-center text-xs">
          By creating an account, you agree to our{" "}
          <PrivacyDialog keycloak>
            <button
              type="button"
              className="hover:text-foreground cursor-pointer underline"
            >
              Privacy Notice
            </button>
          </PrivacyDialog>
          .
        </p>
      </div>
    </AuthShell>
  );
}
