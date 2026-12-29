"use client";

import { Button } from "@/components/ui/button";
import {
  type Flow,
  flows,
  linkById,
  links,
  PART_HEIGHT,
  PART_WIDTH,
  partById,
  parts,
  VIEW,
  zones,
} from "@/lib/architecture";
import { cn } from "@/lib/utils";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { useRef, useState } from "react";

const focusRing =
  "focus-visible:ring-ring/50 outline-none focus-visible:ring-[3px]";

/** The installation's parts as a diagram, with paths to follow step by step. */
export function ArchitectureDiagram() {
  const [flow, setFlow] = useState<Flow>(flows[0]);
  const [step, setStep] = useState(0);
  const [partId, setPartId] = useState<string | null>(null);
  const scroller = useRef<HTMLDivElement>(null);

  const link = linkById.get(flow.steps[step].link)!;
  const part = partId ? partById.get(partId) : undefined;
  // Until a part is chosen, the panel tells about the one the step arrives at.
  const shown = part ?? partById.get(link.to)!;
  const inFlow = new Set(flow.steps.map((item) => item.link));

  function goTo(next: number, inFlow: Flow = flow) {
    setFlow(inFlow);
    setStep(next);
    setPartId(null);
    // On a narrow screen the diagram scrolls sideways: bring the step's arrow into view.
    const box = scroller.current;
    const target = partById.get(linkById.get(inFlow.steps[next].link)!.to)!;
    const middle = (target.x / VIEW.width) * (box?.scrollWidth ?? 0);
    box?.scrollTo({ left: middle - box.clientWidth / 2, behavior: "smooth" });
  }

  return (
    <div className="space-y-5">
      <div
        role="group"
        aria-label="What to follow"
        className="flex flex-wrap gap-2"
      >
        {flows.map((item) => (
          <Button
            key={item.id}
            size="sm"
            variant={item.id === flow.id ? "default" : "outline"}
            aria-pressed={item.id === flow.id}
            onClick={() => goTo(0, item)}
          >
            {item.name}
          </Button>
        ))}
      </div>

      <div
        ref={scroller}
        className="bg-card overflow-x-auto rounded-xl border p-2 sm:p-4"
      >
        <svg
          viewBox={`0 0 ${VIEW.width} ${VIEW.height}`}
          role="group"
          aria-label="The parts of the wizard and its monitoring"
          className="h-auto w-full min-w-[820px]"
        >
          <defs>
            {["idle", "active"].map((name) => (
              <marker
                key={name}
                id={`architecture-${name}`}
                viewBox="0 0 10 10"
                refX="9"
                refY="5"
                markerWidth="7"
                markerHeight="7"
                markerUnits="userSpaceOnUse"
                orient="auto"
              >
                <path
                  d="M0 0 10 5 0 10z"
                  className={
                    name === "active" ? "fill-primary" : "fill-muted-foreground"
                  }
                />
              </marker>
            ))}
          </defs>

          {zones.map((zone) => (
            <g key={zone.id}>
              <rect
                x={zone.x}
                y={zone.y}
                width={zone.width}
                height={zone.height}
                rx={12}
                className="fill-muted/50 stroke-border"
              />
              <text
                x={zone.x + 14}
                y={zone.y + 24}
                className="fill-muted-foreground text-[13px] font-semibold"
              >
                {zone.name}
              </text>
            </g>
          ))}

          {links.map((item) => {
            const active = item.id === link.id && !part;
            return (
              <polyline
                key={item.id}
                points={item.points.map((point) => point.join(",")).join(" ")}
                markerEnd={`url(#architecture-${active ? "active" : "idle"})`}
                className={cn(
                  "fill-none transition-opacity motion-reduce:transition-none",
                  active
                    ? "stroke-primary stroke-[3]"
                    : "stroke-muted-foreground stroke-[1.3]",
                  !active && !inFlow.has(item.id) && "opacity-35",
                )}
              />
            );
          })}

          {parts.map((item) => {
            const active = part
              ? item.id === part.id
              : item.id === link.from || item.id === link.to;
            return (
              <g
                key={item.id}
                role="button"
                tabIndex={0}
                aria-pressed={item.id === partId}
                aria-label={`${item.name}, ${item.sub}`}
                className="group cursor-pointer outline-none"
                onClick={() => setPartId(item.id === partId ? null : item.id)}
                onKeyDown={(event) => {
                  if (event.key !== "Enter" && event.key !== " ") return;
                  event.preventDefault();
                  setPartId(item.id === partId ? null : item.id);
                }}
              >
                <rect
                  x={item.x}
                  y={item.y}
                  width={PART_WIDTH}
                  height={PART_HEIGHT}
                  rx={8}
                  className={cn(
                    "fill-background group-hover:stroke-primary group-focus-visible:stroke-ring group-focus-visible:stroke-[4]",
                    active ? "stroke-primary stroke-[2.5]" : "stroke-border",
                  )}
                />
                <text
                  x={item.x + PART_WIDTH / 2}
                  y={item.y + 22}
                  textAnchor="middle"
                  className="fill-foreground text-[14px] font-semibold"
                >
                  {item.name}
                </text>
                <text
                  x={item.x + PART_WIDTH / 2}
                  y={item.y + 39}
                  textAnchor="middle"
                  className="fill-muted-foreground text-[12px]"
                >
                  {item.sub}
                </text>
              </g>
            );
          })}
        </svg>
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        <section aria-labelledby="flow-heading" className="space-y-3">
          <div className="flex items-start justify-between gap-3">
            <div>
              <h2 id="flow-heading" className="text-lg font-semibold">
                {flow.name}
              </h2>
              <p className="text-muted-foreground text-sm">{flow.intro}</p>
            </div>
            <div className="flex shrink-0 gap-1.5">
              <Button
                size="icon"
                variant="outline"
                aria-label="Previous step"
                disabled={step === 0}
                onClick={() => goTo(step - 1)}
              >
                <ChevronLeft aria-hidden="true" />
              </Button>
              <Button
                size="icon"
                variant="outline"
                aria-label="Next step"
                disabled={step === flow.steps.length - 1}
                onClick={() => goTo(step + 1)}
              >
                <ChevronRight aria-hidden="true" />
              </Button>
            </div>
          </div>
          <ol className="space-y-1">
            {flow.steps.map((item, index) => (
              <li key={item.link}>
                <button
                  type="button"
                  aria-current={index === step ? "step" : undefined}
                  onClick={() => goTo(index)}
                  className={cn(
                    "hover:bg-muted flex w-full gap-3 rounded-md px-3 py-2 text-left text-sm",
                    focusRing,
                    index === step && "bg-primary/10",
                  )}
                >
                  <span className="text-primary w-4 shrink-0 font-semibold tabular-nums">
                    {index + 1}
                  </span>
                  <span>{item.text}</span>
                </button>
              </li>
            ))}
          </ol>
        </section>

        <section
          aria-live="polite"
          aria-label="The chosen part"
          className="bg-card order-first h-fit rounded-xl border p-5 lg:order-none"
        >
          <div className="space-y-3">
            <div>
              <h2 className="text-lg font-semibold">{shown.name}</h2>
              <p className="text-muted-foreground text-sm">{shown.sub}</p>
            </div>
            <p className="text-sm leading-6">{shown.what}</p>
            <div>
              <h3 className="text-sm font-semibold">Protection</h3>
              <p className="text-sm leading-6">{shown.protection}</p>
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}
