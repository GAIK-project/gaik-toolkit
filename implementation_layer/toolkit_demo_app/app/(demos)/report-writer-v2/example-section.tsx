"use client";

import { Wand2 } from "lucide-react";
import { useEffect, useRef } from "react";
import toast from "react-hot-toast";
import { ExampleOverview } from "./components/example-overview";
import { ReportResults } from "./components/report-results";
import { StageStepper } from "./components/stage-stepper";
import type { useReportWriter } from "./use-report-writer";

type ReportWriter = ReturnType<typeof useReportWriter>;

/** The ready-made construction report: look at its sources, run it, check the evidence. */
export function ReportWriterExampleSection({
  rw,
  onCreate,
}: {
  rw: ReportWriter;
  onCreate: () => void;
}) {
  const { examples, loadedExampleId, loadingExample, loadExample } = rw;

  // Choose once while the example tab is open. A linked report and the default
  // must never compete to populate the same form.
  const asked = useRef(false);
  useEffect(() => {
    if (asked.current || !examples.length || loadedExampleId || loadingExample)
      return;
    asked.current = true;
    const id = new URLSearchParams(window.location.search).get("example");
    const linked = id ? examples.find((ex) => ex.id === id) : undefined;
    if (id && !linked)
      toast.error("Unknown report example. Loading the first example instead.");
    void loadExample(linked ?? examples[0]);
  }, [examples, loadedExampleId, loadingExample, loadExample]);

  return (
    <div className="space-y-6">
      <ExampleOverview rw={rw} />

      <StageStepper
        artifacts={rw.artifacts}
        stale={rw.stale}
        running={rw.running}
        ready={rw.ready}
        progress={rw.progress}
        error={rw.error}
        proofread={rw.proofread}
        proofreads={rw.proofreads}
        onProofreadChange={rw.setProofread}
        onRun={rw.run}
        onStop={rw.stop}
        runAllHint="The example is loading."
        description="Uses AI models and takes about two minutes."
      />

      <ReportResults rw={rw} />

      <button
        type="button"
        onClick={onCreate}
        className="text-primary flex items-center gap-2 text-sm font-medium hover:underline"
      >
        <Wand2 className="size-4" />
        Want your own sources, sections and rules? Test on your own data
      </button>
    </div>
  );
}
