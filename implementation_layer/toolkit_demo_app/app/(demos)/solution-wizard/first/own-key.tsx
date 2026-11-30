"use client";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Azure } from "@/components/ui/svgs/azure";
import { Claude } from "@/components/ui/svgs/claude";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { KeyRound } from "lucide-react";
import { useState } from "react";

/** The user's own Claude access, as POST /api/wizard/start takes it. */
export type OwnKey = {
  provider: "anthropic" | "azure";
  api_key: string;
  model: string;
  resource: string;
};

const PROVIDERS = [
  { id: "anthropic", label: "Anthropic", Icon: Claude },
  { id: "azure", label: "Azure Foundry", Icon: Azure },
] as const;

const EMPTY: OwnKey = {
  provider: "anthropic",
  api_key: "",
  model: "claude-sonnet-5-5",
  resource: "",
};

/**
 * Starts the first wizard on the user's own key. The page keeps the key in memory
 * only and sends it once, with the start of a session.
 */
export function OwnKeyDialog({
  current,
  disabled,
  onChange,
}: {
  current: OwnKey | null;
  disabled: boolean;
  /** A key to start a new session on, or null for the server's own. */
  onChange: (key: OwnKey | null) => void;
}) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<OwnKey>(EMPTY);
  const azure = draft.provider === "azure";
  const ready =
    draft.api_key.trim().length >= 20 &&
    !!draft.model.trim() &&
    (!azure || !!draft.resource.trim());

  function changeOpen(next: boolean): void {
    // The typed key does not outlive the dialog; the one in use stays with the page.
    setDraft(current ? { ...current, api_key: "" } : EMPTY);
    setOpen(next);
  }

  return (
    <Dialog open={open} onOpenChange={changeOpen}>
      <DialogTrigger asChild>
        <Button variant="outline" size="sm" disabled={disabled}>
          <KeyRound className="mr-1 h-4 w-4" />
          {current ? "Own key in use" : "Use your own key"}
        </Button>
      </DialogTrigger>
      <DialogContent
        className="ph-no-capture ph-mask max-h-[90dvh] overflow-y-auto sm:max-w-lg"
        data-private
      >
        <DialogHeader>
          <DialogTitle>Use your own key</DialogTitle>
          <DialogDescription>
            The wizard&apos;s agent runs on your Claude account, without this
            site&apos;s cost limit. The key is sent when a session starts, kept
            only while it runs and cleared here on reload.
          </DialogDescription>
        </DialogHeader>
        <form
          id="own-key"
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            if (!ready) return;
            onChange({ ...draft, api_key: draft.api_key.trim() });
            setOpen(false);
          }}
        >
          <ToggleGroup
            type="single"
            variant="outline"
            aria-label="Provider"
            className="grid w-full grid-cols-2"
            value={draft.provider}
            onValueChange={(value) =>
              value &&
              setDraft({ ...draft, provider: value as OwnKey["provider"] })
            }
          >
            {PROVIDERS.map(({ id, label, Icon }) => (
              <ToggleGroupItem
                key={id}
                value={id}
                className="data-[state=on]:border-primary/40 data-[state=on]:bg-primary/10 data-[state=on]:text-primary gap-2"
              >
                <Icon className="size-4" aria-hidden />
                {label}
              </ToggleGroupItem>
            ))}
          </ToggleGroup>
          {azure && (
            <div className="space-y-2">
              <Label htmlFor="own-key-resource">Foundry resource name</Label>
              <Input
                id="own-key-resource"
                value={draft.resource}
                onChange={(e) =>
                  setDraft({ ...draft, resource: e.target.value })
                }
                placeholder="my-resource, not a URL"
                autoComplete="off"
              />
            </div>
          )}
          <div className="space-y-2">
            <Label htmlFor="own-key-model">
              {azure ? "Claude deployment" : "Model"}
            </Label>
            <Input
              id="own-key-model"
              value={draft.model}
              onChange={(e) => setDraft({ ...draft, model: e.target.value })}
              autoComplete="off"
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="own-key-value">API key</Label>
            <Input
              id="own-key-value"
              type="password"
              value={draft.api_key}
              onChange={(e) => setDraft({ ...draft, api_key: e.target.value })}
              autoComplete="off"
            />
          </div>
        </form>
        <DialogFooter>
          {current && (
            <Button
              variant="outline"
              onClick={() => {
                onChange(null);
                setOpen(false);
              }}
            >
              Use the server&apos;s key
            </Button>
          )}
          <Button type="submit" form="own-key" disabled={!ready}>
            Start a new session
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
