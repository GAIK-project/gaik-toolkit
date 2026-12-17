"use client";

import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import {
  MAX_WEB_INSTRUCTIONS,
  webSearchProblem,
  type WebResearchSettings,
  type WebSearchForm,
} from "@/lib/report-writer/web-research";
import { cn } from "@/lib/utils";
import { Globe } from "lucide-react";

/**
 * The optional web search. Off by default; an example fills in its domains and
 * instructions. When it is on, 1. Normalize also searches the domains and adds the
 * findings to the normalized sources as one more secondary document, next to the
 * normalized files.
 */
export function WebSearchSource({
  web,
  onWebChange,
  settings,
  disabled,
}: {
  web: WebSearchForm;
  onWebChange: (web: WebSearchForm) => void;
  /** The API's settings; null while they load or when they cannot be read. */
  settings: WebResearchSettings | null;
  disabled?: boolean;
}) {
  if (settings && !settings.enabled) {
    return (
      <p className="text-muted-foreground flex items-center gap-2 text-xs">
        <Globe className="h-3.5 w-3.5" />
        Web search is not turned on in this demo.
      </p>
    );
  }
  const allowed = settings?.allowed_domains ?? [];
  const problem = webSearchProblem(web.domains, web.instructions, allowed);
  const set = (change: Partial<WebSearchForm>) =>
    onWebChange({ ...web, ...change });

  return (
    <div className="space-y-3 rounded-md border p-3">
      <div className="flex items-center justify-between gap-2">
        <Label
          htmlFor="web-search-on"
          className="flex items-center gap-2 text-sm"
        >
          <Globe className="h-4 w-4" />
          Web search as a source{" "}
          <span className="text-muted-foreground font-normal">(optional)</span>
        </Label>
        <Switch
          id="web-search-on"
          checked={web.on}
          onCheckedChange={(on) => set({ on })}
          disabled={disabled || !settings}
        />
      </div>
      {web.on && (
        <div className="space-y-3">
          <div className="space-y-1">
            <Label htmlFor="web-domains" className="text-xs">
              Domains to search
            </Label>
            <Input
              id="web-domains"
              value={web.domains}
              onChange={(e) => set({ domains: e.target.value })}
              placeholder={
                allowed.length ? allowed.join(", ") : "kela.fi, stat.fi"
              }
              disabled={disabled}
            />
            {allowed.length > 0 && (
              <p className="text-muted-foreground text-xs">
                This demo can search: {allowed.join(", ")}
              </p>
            )}
          </div>
          <div className="flex items-center gap-2">
            <span className="text-xs">The web document is a</span>
            <button
              type="button"
              disabled={disabled}
              title="Primary sources are the evidence; secondary sources give background"
              onClick={() =>
                set({
                  sourceClass:
                    web.sourceClass === "primary" ? "secondary" : "primary",
                })
              }
              className={cn(
                "shrink-0 rounded-full border px-2 py-0.5 font-mono text-xs transition-colors",
                web.sourceClass === "primary"
                  ? "border-primary bg-primary text-primary-foreground"
                  : "border-border bg-muted text-muted-foreground",
                disabled && "pointer-events-none opacity-50",
              )}
            >
              {web.sourceClass}
            </button>
            <span className="text-muted-foreground text-xs">
              source (click to switch)
            </span>
          </div>
          <div className="space-y-1">
            <Label htmlFor="web-instructions" className="text-xs">
              What information to search for
            </Label>
            <Textarea
              id="web-instructions"
              value={web.instructions}
              onChange={(e) => set({ instructions: e.target.value })}
              maxLength={MAX_WEB_INSTRUCTIONS}
              placeholder="Who can get the general housing allowance, and how is it applied for?"
              className="min-h-[70px] resize-y text-sm"
              disabled={disabled}
            />
          </div>
          {problem && <p className="text-destructive text-xs">{problem}</p>}
          <p className="text-muted-foreground text-xs">
            Runs with 1. Normalize: an AI model searches the domains (at most{" "}
            {settings?.max_searches ?? 4} searches and{" "}
            {settings?.max_sources ?? 6} pages) and writes the findings as one
            more normalized source. Each quote in it was checked to stand on the
            page it cites; check the findings before you rely on them. Your
            instructions are sent to the search service.
          </p>
        </div>
      )}
    </div>
  );
}
