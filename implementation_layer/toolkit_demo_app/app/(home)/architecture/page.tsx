import { buttonVariants } from "@/components/ui/button";
import { ArrowRight, BookOpen } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import { ArchitectureDiagram } from "./diagram";

const INSTALLATION =
  "https://gaik-project.github.io/gaik-toolkit/installation/";

export const metadata: Metadata = {
  title: "Architecture",
  description:
    "The parts of the Solution Configuration Wizard and its monitoring, and how they work together.",
};

export default function ArchitecturePage() {
  return (
    <div className="space-y-8">
      <header className="space-y-2">
        <h1 className="font-serif text-3xl font-semibold tracking-tight md:text-4xl">
          Architecture
        </h1>
        <p className="text-muted-foreground max-w-2xl">
          The parts of the Solution Configuration Wizard and its monitoring in a
          full installation. Follow what happens one step at a time, or choose a
          part to see what it does and how it is protected.
        </p>
      </header>

      <ArchitectureDiagram />

      <section
        aria-labelledby="own-installation"
        className="space-y-3 border-t pt-8"
      >
        <h2 id="own-installation" className="font-serif text-2xl font-semibold">
          In your own installation
        </h2>
        <p className="text-muted-foreground max-w-2xl">
          The project&apos;s own code is open source. The default agent, Claude
          Code, and a cloud model have terms of their own. Monitoring is
          optional. The lightest installation, on your own computer, has no
          Keycloak, malware scanner or test runs.
        </p>
        <div className="flex flex-wrap gap-3">
          <a
            href={INSTALLATION}
            target="_blank"
            rel="noopener noreferrer"
            className={buttonVariants({ className: "gap-2" })}
          >
            <BookOpen className="size-4" aria-hidden="true" />
            How to install it
          </a>
          <Link
            href="/solution-wizard"
            className={buttonVariants({
              variant: "outline",
              className: "gap-2",
            })}
          >
            Open the Solution Wizard
            <ArrowRight className="size-4" aria-hidden="true" />
          </Link>
        </div>
      </section>
    </div>
  );
}
