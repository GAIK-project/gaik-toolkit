"use client";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { apiFetch, RateLimitError } from "@/lib/api-client";
import {
  MAX_WEB_INSTRUCTIONS,
  parseDomains,
  uniqueName,
  webSearchProblem,
  type WebResearchResult,
  type WebResearchSettings,
} from "@/lib/report-writer/web-research";
import { processSSEStream } from "@/lib/sse";
import { Globe, Loader2, Search } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import type { SourceRow } from "./source-list";

const ENDPOINT = "/api/report-writer-v2/web-research";

/**
 * The optional web source. Off by default; when turned on, the user gives the
 * domains to search and what to look for. The result, one Markdown document of
 * findings whose quotes were found on the cited pages, joins the sources as a
 * secondary file, like an uploaded document.
 */
export function WebSearchSource({
  sources,
  onSourcesChange,
  disabled,
}: {
  sources: SourceRow[];
  onSourcesChange: (rows: SourceRow[]) => void;
  disabled?: boolean;
}) {
  const [settings, setSettings] = useState<WebResearchSettings | null>(null);
  const [on, setOn] = useState(false);
  const [domains, setDomains] = useState("");
  const [instructions, setInstructions] = useState("");
  const [running, setRunning] = useState(false);
  const [progress, setProgress] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [last, setLast] = useState<WebResearchResult | null>(null);
  const abort = useRef<AbortController | null>(null);

  useEffect(() => {
    let live = true;
    fetch(ENDPOINT)
      .then((r) => (r.ok ? r.json() : null))
      .then((s) => live && setSettings(s))
      .catch(() => live && setSettings(null));
    return () => {
      live = false;
      abort.current?.abort();
    };
  }, []);

  const allowed = settings?.allowed_domains ?? [];
  const problem = webSearchProblem(domains, instructions, allowed);

  async function search() {
    if (problem) return;
    setRunning(true);
    setError(null);
    setProgress([]);
    setLast(null);
    const controller = new AbortController();
    abort.current = controller;
    try {
      const response = await apiFetch(ENDPOINT, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          instructions: instructions.trim(),
          domains: parseDomains(domains),
        }),
        signal: controller.signal,
      });
      if (!response.ok) {
        let detail = `The server answered ${response.status}.`;
        try {
          const body = await response.json();
          detail = body.error ?? body.detail ?? detail;
        } catch {
          // keep the status text
        }
        throw new Error(
          typeof detail === "string" ? detail : JSON.stringify(detail),
        );
      }
      const results: WebResearchResult[] = [];
      const errors: string[] = [];
      await processSSEStream<WebResearchResult>(response, {
        onResult: (data) => results.push(data),
        onError: (message) => errors.push(message),
        onCustomEvent: (event) => {
          if (event.type === "progress")
            setProgress((p) => [...p, String(event.data.message)]);
        },
      });
      if (errors.length) throw new Error(errors.join("\n"));
      const result = results.at(-1);
      if (!result) throw new Error("The web search ended without a result.");
      setLast(result);
      if (result.findings > 0) {
        const name = uniqueName(
          result.file_name,
          sources.map((r) => r.name),
        );
        const file = new File([result.markdown], name, {
          type: "text/markdown",
        });
        onSourcesChange([...sources, { name, sourceClass: "secondary", file }]);
      }
    } catch (e) {
      if (e instanceof RateLimitError) return; // apiFetch already showed a toast
      if (controller.signal.aborted) return;
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setRunning(false);
      abort.current = null;
    }
  }

  if (settings && !settings.enabled) {
    return (
      <p className="text-muted-foreground flex items-center gap-2 text-xs">
        <Globe className="h-3.5 w-3.5" />
        Web search is not turned on in this demo.
      </p>
    );
  }

  return (
    <div className="space-y-3 rounded-md border p-3">
      <div className="flex items-center justify-between gap-2">
        <Label
          htmlFor="web-search-on"
          className="flex items-center gap-2 text-sm"
        >
          <Globe className="h-4 w-4" />
          Add a web search as a source{" "}
          <span className="text-muted-foreground font-normal">(optional)</span>
        </Label>
        <Switch
          id="web-search-on"
          checked={on}
          onCheckedChange={setOn}
          disabled={disabled || running || !settings}
        />
      </div>
      {on && (
        <div className="space-y-3">
          <div className="space-y-1">
            <Label htmlFor="web-domains" className="text-xs">
              Domains to search
            </Label>
            <Input
              id="web-domains"
              value={domains}
              onChange={(e) => setDomains(e.target.value)}
              placeholder={
                allowed.length ? allowed.join(", ") : "kela.fi, stat.fi"
              }
              disabled={disabled || running}
            />
            {allowed.length > 0 && (
              <p className="text-muted-foreground text-xs">
                This demo can search: {allowed.join(", ")}
              </p>
            )}
          </div>
          <div className="space-y-1">
            <Label htmlFor="web-instructions" className="text-xs">
              What information to search for
            </Label>
            <Textarea
              id="web-instructions"
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
              maxLength={MAX_WEB_INSTRUCTIONS}
              placeholder="Who can get the general housing allowance, and how is it applied for?"
              className="min-h-[70px] resize-y text-sm"
              disabled={disabled || running}
            />
          </div>
          <div className="flex items-center gap-2">
            <Button
              size="sm"
              onClick={search}
              disabled={disabled || running || !!problem}
            >
              {running ? (
                <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" />
              ) : (
                <Search className="mr-1 h-3.5 w-3.5" />
              )}
              Search and add as a source
            </Button>
            {running && (
              <Button
                size="sm"
                variant="ghost"
                onClick={() => abort.current?.abort()}
              >
                Stop
              </Button>
            )}
          </div>
          {problem && (domains || instructions) && (
            <p className="text-muted-foreground text-xs">{problem}</p>
          )}
          {running && progress.length > 0 && (
            <p className="text-muted-foreground truncate text-xs">
              {progress.at(-1)}
            </p>
          )}
          {error && (
            <p className="text-destructive text-xs whitespace-pre-wrap">
              {error}
            </p>
          )}
          {last && (
            <p className="text-muted-foreground text-xs">
              {last.findings > 0
                ? `Added ${last.findings} finding(s) from ${last.sources.filter((s) => s.available).length} page(s) as a secondary source; ${last.verified} quote(s) were found on their pages, ${last.unverified} were not and were left out.`
                : "No finding could be backed by a quote from the pages searched, so nothing was added. Try other domains or wording."}
            </p>
          )}
          <p className="text-muted-foreground text-xs">
            An AI model searches the domains and writes the findings; each quote
            in the added file was checked to stand on the page it cites. Check
            the findings before you rely on them. Your instructions are sent to
            the search service.
          </p>
        </div>
      )}
    </div>
  );
}
