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
import { KeyRound } from "lucide-react";
import { useState } from "react";

/** The form of an Anthropic API key; the API checks the key itself with Anthropic. */
const KEY_FORMAT = /^sk-ant-[A-Za-z0-9_-]{20,250}$/;

/**
 * Starts the first wizard on the user's own Anthropic API key. The page keeps
 * the key in memory only and sends it with the session's requests.
 */
export function OwnKeyDialog({
  current,
  disabled,
  onChange,
}: {
  current: string | null;
  disabled: boolean;
  /** A key to start a new session on, or null for the server's own. */
  onChange: (key: string | null) => void;
}) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState("");
  const key = draft.trim();
  const ready = KEY_FORMAT.test(key);

  function changeOpen(next: boolean): void {
    // The typed key does not outlive the dialog; the one in use stays with the page.
    setDraft("");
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
          <DialogTitle>Use your own Anthropic API key</DialogTitle>
          <DialogDescription>
            The wizard runs on your Anthropic account, without this site&apos;s
            daily and cost limits. A new session starts, so download any files
            you need first. The key is kept only while the session runs and is
            cleared here on reload.
          </DialogDescription>
        </DialogHeader>
        <form
          id="own-key"
          className="space-y-2"
          onSubmit={(event) => {
            event.preventDefault();
            if (!ready) return;
            onChange(key);
            setOpen(false);
          }}
        >
          <Label htmlFor="own-key-value">Anthropic API key</Label>
          <Input
            id="own-key-value"
            type="password"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder="sk-ant-…"
            autoComplete="off"
            aria-invalid={!!key && !ready}
          />
          {key && !ready && (
            <p className="text-destructive text-xs">
              An Anthropic API key starts with sk-ant-.
            </p>
          )}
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
