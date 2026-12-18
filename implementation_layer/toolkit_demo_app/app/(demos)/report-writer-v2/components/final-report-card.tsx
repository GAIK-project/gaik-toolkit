"use client";

import { MessageResponse } from "@/components/ai-elements/message";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  STAGES,
  type Stage,
  type Staleness,
  staleHint,
} from "@/lib/report-writer/workspace";
import type { ProofreadLog } from "@/lib/report-writer/proofread";
import {
  CheckCheck,
  ChevronDown,
  ChevronUp,
  Download,
  Eye,
  EyeOff,
  FileText,
  Loader2,
  RefreshCw,
} from "lucide-react";
import { useState } from "react";

import { DOCX_MIME, downloadBlob } from "./artifact-browser";

interface FinalReportCardProps {
  title: string;
  markdown: string | undefined;
  docx: Uint8Array<ArrayBuffer> | null;
  sectionCount: number;
  stale: Staleness;
  running: Stage | null;
  proofreadLog?: ProofreadLog | null;
  onRebuild: () => void;
  /** Show the preview from the start. */
  defaultPreview?: boolean;
}

/** The finished report: its state, downloads and a preview. */
export function FinalReportCard({
  title,
  markdown,
  docx,
  sectionCount,
  stale,
  running,
  proofreadLog,
  onRebuild,
  defaultPreview = false,
}: FinalReportCardProps) {
  const [preview, setPreview] = useState(defaultPreview);
  const [showEdits, setShowEdits] = useState(false);
  const hint = staleHint(stale, "report/report.md");
  const name = title.replace(/[\\/:*?"<>|]+/g, "").trim() || "report";
  const ready = markdown !== undefined && !running;
  const words = markdown?.split(/\s+/).filter(Boolean).length ?? 0;

  const status = running ? (
    <Badge variant="outline" className="gap-1">
      <Loader2 className="h-3 w-3 animate-spin" />
      {running === "rebuild"
        ? "Rebuilding…"
        : running === "proofread"
          ? "Proofreading…"
          : `Writing… (stage ${STAGES.indexOf(running) + 1} of 3)`}
    </Badge>
  ) : markdown === undefined ? (
    <Badge variant="outline" className="text-muted-foreground">
      Not written yet
    </Badge>
  ) : hint ? (
    <Badge variant="outline" className="border-amber-500 text-amber-600">
      Out of date
    </Badge>
  ) : (
    <Badge className="bg-green-600 text-white hover:bg-green-600">
      Report ready
    </Badge>
  );

  return (
    <Card className={ready && !hint ? "border-green-600/50" : undefined}>
      <CardHeader className="flex flex-row items-start justify-between gap-2 space-y-0 pb-3">
        <div>
          <CardTitle className="flex items-center gap-2 text-base">
            <FileText className="h-4 w-4" />
            Final report
          </CardTitle>
          <CardDescription>
            {markdown === undefined
              ? "Run all to write the report."
              : `${sectionCount} sections · ${words.toLocaleString("en-US")} words`}
          </CardDescription>
        </div>
        {status}
      </CardHeader>
      <CardContent className="space-y-3">
        {ready && hint && (
          <div className="flex items-center justify-between gap-2 text-xs text-amber-600">
            <span>
              Inputs changed after this report was written. {hint} to update it.
            </span>
            {hint === "Rebuild report" && (
              <Button size="xs" variant="outline" onClick={onRebuild}>
                <RefreshCw className="h-3 w-3" />
                Rebuild report
              </Button>
            )}
          </div>
        )}
        <div className="flex flex-wrap gap-2">
          {ready && !docx ? (
            <p className="text-muted-foreground w-full text-xs">
              This run wrote no DOCX. Turn on Generate DOCX under Settings, then
              rebuild the report.
            </p>
          ) : (
            <Button
              className="flex-1"
              disabled={!ready}
              onClick={() => downloadBlob(docx!, `${name}.docx`, DOCX_MIME)}
            >
              <Download className="mr-2 h-4 w-4" />
              Download report (.docx)
            </Button>
          )}
          <Button
            variant="outline"
            disabled={!ready}
            onClick={() =>
              downloadBlob(markdown!, `${name}.md`, "text/markdown")
            }
          >
            <Download className="mr-2 h-4 w-4" />
            .md
          </Button>
          <Button
            variant="outline"
            disabled={!ready}
            onClick={() => setPreview((p) => !p)}
          >
            {preview ? (
              <EyeOff className="mr-2 h-4 w-4" />
            ) : (
              <Eye className="mr-2 h-4 w-4" />
            )}
            Preview
          </Button>
        </div>
        {ready && proofreadLog && (
          <div className="space-y-2 rounded-md border bg-muted/30 p-3 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <CheckCheck className="size-3.5 text-green-600" />
                <span className="font-medium">
                  Proofread complete:{" "}
                  {proofreadLog.applied.length === 0
                    ? "no edits needed"
                    : `${proofreadLog.applied.length} surgical ${proofreadLog.applied.length === 1 ? "edit" : "edits"} applied`}
                </span>
                {proofreadLog.unresolved.length > 0 && (
                  <Badge
                    variant="outline"
                    className="border-amber-500 text-[10px] text-amber-700"
                  >
                    {proofreadLog.unresolved.length} unresolved
                  </Badge>
                )}
              </div>
              {(proofreadLog.applied.length > 0 ||
                proofreadLog.unresolved.length > 0) && (
                <Button
                  type="button"
                  size="xs"
                  variant="ghost"
                  onClick={() => setShowEdits((open) => !open)}
                >
                  {showEdits ? (
                    <>
                      <ChevronUp className="mr-1 size-3" />
                      Hide edits
                    </>
                  ) : (
                    <>
                      <ChevronDown className="mr-1 size-3" />
                      Show edits
                    </>
                  )}
                </Button>
              )}
            </div>
            {showEdits && (
              <div className="max-h-[260px] space-y-2 overflow-y-auto pt-1">
                {proofreadLog.applied.map((edit, idx) => (
                  <div
                    key={`applied-${idx}`}
                    className="bg-background space-y-1 rounded border p-2"
                  >
                    <p className="text-muted-foreground">{edit.reason}</p>
                    <p className="font-mono text-[11px] text-red-700 line-through">
                      {edit.search}
                    </p>
                    <p className="font-mono text-[11px] text-green-700">
                      {edit.replace || "(deleted)"}
                    </p>
                  </div>
                ))}
                {proofreadLog.unresolved.map((edit, idx) => (
                  <div
                    key={`unresolved-${idx}`}
                    className="space-y-1 rounded border border-amber-500/50 bg-amber-50/40 p-2"
                  >
                    <p className="font-medium text-amber-800">
                      Unresolved: {edit.reason}
                    </p>
                    <p className="font-mono text-[11px]">{edit.search}</p>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
        {ready && preview && (
          <div className="max-h-[480px] overflow-y-auto rounded-md border p-3">
            <MessageResponse className="text-sm">{markdown}</MessageResponse>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
