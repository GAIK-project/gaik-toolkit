"use client";

import { useState, useEffect, useCallback } from "react";
import { loadFeedback, storeFeedback } from "./actions";
import type { DemoType, Feedback, FeedbackFormData } from "@/lib/types";

interface UseFeedbackReturn {
  /** `saved` is false for a draft that only this browser has. */
  feedback: (Feedback & { saved: boolean }) | null;
  isLoading: boolean;
  isAuthenticated: boolean;
  saveFeedback: (data: FeedbackFormData) => Promise<boolean>;
}

const STORAGE_KEY_PREFIX = "gaik-feedback-";

function getLocalFeedback(demoType: DemoType): FeedbackFormData | null {
  if (typeof window === "undefined") return null;
  const stored = localStorage.getItem(`${STORAGE_KEY_PREFIX}${demoType}`);
  return stored ? JSON.parse(stored) : null;
}

function setLocalFeedback(demoType: DemoType, data: FeedbackFormData): void {
  if (typeof window === "undefined") return;
  localStorage.setItem(
    `${STORAGE_KEY_PREFIX}${demoType}`,
    JSON.stringify(data),
  );
}

export function useFeedback(demoType: DemoType): UseFeedbackReturn {
  const [feedback, setFeedback] = useState<UseFeedbackReturn["feedback"]>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isAuthenticated, setIsAuthenticated] = useState(false);

  useEffect(() => {
    let current = true;
    void (async () => {
      setIsLoading(true);
      const saved = await loadFeedback(demoType).catch(() => null);
      if (!current) return;
      setIsAuthenticated(!!saved);
      // What was typed here but never reached the server.
      const local = saved && !saved.feedback && getLocalFeedback(demoType);
      setFeedback(
        saved?.feedback
          ? { ...saved.feedback, saved: true }
          : local
            ? {
                rating: local.rating,
                comment: local.comment || null,
                saved: false,
              }
            : null,
      );
      setIsLoading(false);
    })();
    return () => {
      current = false;
    };
  }, [demoType]);

  const saveFeedback = useCallback(
    async (data: FeedbackFormData): Promise<boolean> => {
      if (!isAuthenticated) return false;
      // Save to localStorage first for persistence
      setLocalFeedback(demoType, data);
      const result = await storeFeedback(demoType, data).catch(() => null);
      if (!result) return false;
      setFeedback({ ...result, saved: true });
      return true;
    },
    [demoType, isAuthenticated],
  );

  return {
    feedback,
    isLoading,
    isAuthenticated,
    saveFeedback,
  };
}
