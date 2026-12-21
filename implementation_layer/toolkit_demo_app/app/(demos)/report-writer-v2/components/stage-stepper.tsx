"use client";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { RunButton } from "@/components/demo/run-button";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import {
  DEFAULT_PROOFREAD_INSTRUCTIONS,
  MAX_PROOFREAD_INSTRUCTIONS,
  parseProofreadLog,
  proofreadProblem,
  type ProofreadForm,
} from "@/lib/report-writer/proofread";
import { cn } from "@/lib/utils";
import type { Staleness, Stage } from "@/lib/report-writer/workspace";
import {
  AlertTriangle,
  Check,
  CheckCheck,
  FileText,
  Layers,
  Loader2,
  Mic,
  PenLine,
  RotateCcw,
  Sparkles,
  type LucideIcon,
} from "lucide-react";
import { ProgressStream } from "../../report-writer/components/progress-stream";

type StageId = "normalize" | "curate" | "synthesize";

const STAGE_INFO: {
  id: StageId;
  title: string;
  text: string;
  folder: string;
  icon: LucideIcon;
}[] = [
  {
    id: "normalize",
    title: "1. Normalize",
    text: "Turns every source into text: documents are parsed, tables read, images described and recordings transcribed.",
    folder: "normalized/",
    icon: Mic,
  },
  {
    id: "curate",
    title: "2. Curate",
    text: "Collects facts for each section, each with the exact quote, the file and the place it came from. Flags missing items and conflicts.",
    folder: "knowledge/",
    icon: Layers,
  },
  {
    id: "synthesize",
    title: "3. Synthesize",
    text: "Writes each section from its own facts, has a second model review it, and builds the report.",
    folder: "report/sections/",
    icon: PenLine,
  },
];

function filesIn(artifacts: Record<string, string>, folder: string) {
  return Object.keys(artifacts).filter((path) => path.startsWith(folder))
    .length;
}

/** The pipeline stages: what each does, where it stands, and how to run it. */
export function StageStepper({
  artifacts,
  stale,
  running,
  ready,
  progress,
  error,
  proofread,
  proofreads,
  onProofreadChange,
  onRun,
  onStop,
  runAllHint,
  description,
  stacked = false,
}: {
  artifacts: Record<string, string>;
  stale: Staleness;
  running: Stage | null;
  ready: Record<Stage, boolean>;
  progress: string[];
  error: string | null;
  proofread: ProofreadForm;
  /** Whether the API's gaik has the proofread stage; Stage 4 is hidden without it. */
  proofreads: boolean;
  onProofreadChange: (next: ProofreadForm) => void;
  onRun: (stages: Stage[]) => void;
  onStop: () => void;
  /** Says what is missing, when Run all is not possible yet. */
  runAllHint?: string;
  /** One line under the title, such as how long a run takes. */
  description?: string;
  /** One stage under the other, for a narrow column. */
  stacked?: boolean;
}) {
  const busy = running !== null;
  const status = (id: StageId) => {
    if (running === id) return "running" as const;
    const done = filesIn(
      artifacts,
      STAGE_INFO.find((s) => s.id === id)!.folder,
    );
    if (done === 0) return "todo" as const;
    if (id === "curate" && stale.knowledge) return "stale" as const;
    if (id === "synthesize" && stale.report) return "stale" as const;
    return "done" as const;
  };

  const proofreadLog = parseProofreadLog(
    artifacts["report/proofread_log.json"],
  );
  const proofreadError = proofreadProblem(proofread.instructions);
  const proofreadState =
    running === "proofread"
      ? ("running" as const)
      : !proofreadLog
        ? ("todo" as const)
        : stale.report || stale.assembled
          ? ("stale" as const)
          : ("done" as const);
  const proofreadOn = proofreads && proofread.on;
  const allStages: Stage[] = proofreadOn
    ? ["normalize", "curate", "synthesize", "proofread"]
    : ["normalize", "curate", "synthesize"];
  const canRunAll =
    ready.normalize && (!proofreadOn || proofreadError === null);
  const instructionsEdited =
    proofread.instructions.trim() !== DEFAULT_PROOFREAD_INSTRUCTIONS.trim();

  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-3 space-y-0 pb-3">
        <div className="space-y-1">
          <CardTitle className="text-base">Write the report</CardTitle>
          {description && (
            <p className="text-muted-foreground text-sm">{description}</p>
          )}
        </div>
        <div className="flex gap-2">
          <RunButton
            running={busy}
            onRun={() => onRun(allStages)}
            onStop={onStop}
            icon={Sparkles}
            size="lg"
            disabled={!canRunAll}
          >
            {proofreadOn ? "Run all four stages" : "Run all three stages"}
          </RunButton>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        {!ready.normalize && !busy && runAllHint && (
          <p className="text-muted-foreground text-sm">{runAllHint}</p>
        )}

        <ol className={cn("grid gap-3", !stacked && "md:grid-cols-3")}>
          {STAGE_INFO.map((stage, index) => {
            const state = status(stage.id);
            const count = filesIn(artifacts, stage.folder);
            return (
              <li
                key={stage.id}
                className={cn(
                  "bg-card relative flex flex-col gap-2 rounded-xl border p-4",
                  state === "running" &&
                    "border-primary ring-primary/20 ring-2",
                  state === "done" && "border-green-600/50",
                  state === "stale" && "border-amber-500/60",
                )}
              >
                <div className="flex items-center gap-2">
                  <span
                    className={cn(
                      "flex size-8 shrink-0 items-center justify-center rounded-full",
                      state === "done"
                        ? "bg-green-600 text-white"
                        : state === "running"
                          ? "bg-primary text-primary-foreground"
                          : "bg-primary/10 text-primary",
                    )}
                  >
                    {state === "done" ? (
                      <Check className="size-4" />
                    ) : state === "running" ? (
                      <Loader2 className="size-4 animate-spin" />
                    ) : (
                      <stage.icon className="size-4" />
                    )}
                  </span>
                  <h4 className="font-semibold">{stage.title}</h4>
                  {index < STAGE_INFO.length - 1 && !stacked && (
                    <span className="text-muted-foreground ml-auto hidden text-lg md:block">
                      →
                    </span>
                  )}
                </div>
                <p className="text-muted-foreground flex-1 text-sm leading-5">
                  {stage.text}
                </p>
                <div className="flex flex-wrap items-center gap-2">
                  {state === "todo" && (
                    <Badge variant="outline" className="text-muted-foreground">
                      Not run yet
                    </Badge>
                  )}
                  {state === "running" && <Badge>Running…</Badge>}
                  {state === "done" && (
                    <Badge className="bg-green-600 text-white hover:bg-green-600">
                      Done · {count} {count === 1 ? "file" : "files"}
                    </Badge>
                  )}
                  {state === "stale" && (
                    <Badge
                      variant="outline"
                      className="border-amber-500 text-amber-700"
                    >
                      Out of date
                    </Badge>
                  )}
                  <Button
                    size="xs"
                    variant="outline"
                    className="ml-auto"
                    onClick={() => onRun([stage.id])}
                    disabled={busy || !ready[stage.id]}
                  >
                    {state === "todo" ? "Run" : "Run again"}
                  </Button>
                </div>
              </li>
            );
          })}
        </ol>

        {/* Optional Stage 4: full-report proofreading with surgical search-and-replace
            edits, shown once the API's gaik has it (the image installs gaik from PyPI). */}
        {proofreads && (
          <div
            className={cn(
              "bg-card space-y-3 rounded-xl border p-4",
              proofreadState === "running" &&
                "border-primary ring-primary/20 ring-2",
              proofreadState === "done" && "border-green-600/50",
              proofreadState === "stale" && "border-amber-500/60",
            )}
          >
            <div className="flex flex-wrap items-center gap-2">
              <span
                className={cn(
                  "flex size-8 shrink-0 items-center justify-center rounded-full",
                  proofreadState === "done"
                    ? "bg-green-600 text-white"
                    : proofreadState === "running"
                      ? "bg-primary text-primary-foreground"
                      : "bg-primary/10 text-primary",
                )}
              >
                {proofreadState === "done" ? (
                  <Check className="size-4" />
                ) : proofreadState === "running" ? (
                  <Loader2 className="size-4 animate-spin" />
                ) : (
                  <CheckCheck className="size-4" />
                )}
              </span>
              <Label
                htmlFor="rw2-proofread-on"
                className="flex cursor-pointer items-center gap-2 text-sm font-semibold"
              >
                4. Proofread
                <span className="text-muted-foreground font-normal">
                  (optional)
                </span>
              </Label>
              {proofreadState === "running" && <Badge>Running…</Badge>}
              {proofreadState === "done" && proofreadLog && (
                <Badge className="bg-green-600 text-white hover:bg-green-600">
                  Done · {proofreadLog.applied.length}{" "}
                  {proofreadLog.applied.length === 1 ? "edit" : "edits"}
                </Badge>
              )}
              {proofreadState === "stale" && (
                <Badge
                  variant="outline"
                  className="border-amber-500 text-amber-700"
                >
                  Out of date
                </Badge>
              )}
              <Switch
                id="rw2-proofread-on"
                className="ml-auto"
                checked={proofread.on}
                onCheckedChange={(on) =>
                  onProofreadChange({ ...proofread, on })
                }
                disabled={busy}
              />
            </div>

            <p className="text-muted-foreground text-sm leading-5">
              Final check of the full assembled report for typos, Markdown
              formatting and cross-section coherence. Applies surgical
              search-and-replace edits only — never rewrites full sections.
            </p>

            {proofread.on && (
              <div className="space-y-2.5 border-t pt-3">
                <div className="flex items-center justify-between gap-2">
                  <Label
                    htmlFor="rw2-proofread-instructions"
                    className="text-xs font-medium"
                  >
                    Proofreading instructions
                  </Label>
                  {instructionsEdited && (
                    <Button
                      type="button"
                      size="xs"
                      variant="ghost"
                      disabled={busy}
                      onClick={() =>
                        onProofreadChange({
                          ...proofread,
                          instructions: DEFAULT_PROOFREAD_INSTRUCTIONS,
                        })
                      }
                    >
                      <RotateCcw className="mr-1 size-3" />
                      Reset to default
                    </Button>
                  )}
                </div>
                <Textarea
                  id="rw2-proofread-instructions"
                  value={proofread.instructions}
                  onChange={(e) =>
                    onProofreadChange({
                      ...proofread,
                      instructions: e.target.value,
                    })
                  }
                  maxLength={MAX_PROOFREAD_INSTRUCTIONS}
                  disabled={busy}
                  className="min-h-[140px] resize-y text-xs leading-relaxed"
                />
                {proofreadError && (
                  <p className="text-destructive text-xs">{proofreadError}</p>
                )}
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="text-muted-foreground text-xs">
                    Included in Run all, or run on its own once a report draft
                    exists.
                  </p>
                  <Button
                    size="xs"
                    variant="outline"
                    onClick={() => onRun(["proofread"])}
                    disabled={busy || !ready.proofread}
                  >
                    {proofreadState === "todo" ? "Run" : "Run again"}
                  </Button>
                </div>
              </div>
            )}
          </div>
        )}

        {stale.assembled && !busy && "report/report.md" in artifacts && (
          <div className="flex flex-wrap items-center gap-2 text-sm text-amber-700">
            <FileText className="size-4" />
            You edited a section after the report was built.
            <Button
              size="xs"
              variant="outline"
              onClick={() => onRun(["rebuild"])}
            >
              Rebuild report
            </Button>
          </div>
        )}

        {progress.length > 0 && (
          <ProgressStream
            messages={progress}
            isRunning={busy}
            className="w-full"
          />
        )}

        {error && (
          <Alert variant="destructive">
            <AlertTriangle className="size-4" />
            <AlertDescription className="text-xs whitespace-pre-wrap">
              {error}
            </AlertDescription>
          </Alert>
        )}
      </CardContent>
    </Card>
  );
}
