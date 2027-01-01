"use server";

import { cookies } from "next/headers";
import { z } from "zod";
import { signedInAccount } from "@/lib/accounts/session";
import { accountStore } from "@/lib/accounts/store";
import type { Feedback } from "@/lib/types";

const demoTypeSchema = z.string().regex(/^[a-z0-9-]{1,40}$/);
const feedbackSchema = z.object({
  rating: z.number().int().min(1).max(5),
  comment: z.string().trim().max(500).optional(),
});

/** The signed-in user's own feedback on a demo; null for a visitor. */
export async function loadFeedback(
  demoType: string,
): Promise<{ feedback: Feedback | null } | null> {
  const demo = demoTypeSchema.parse(demoType);
  const account = await signedInAccount(await cookies());
  if (!account) return null;
  return { feedback: await accountStore().feedback(account.user_id, demo) };
}

/** Save it, over the user's earlier one; null when it was not saved. */
export async function storeFeedback(
  demoType: string,
  data: unknown,
): Promise<Feedback | null> {
  const demo = demoTypeSchema.safeParse(demoType);
  const given = feedbackSchema.safeParse(data);
  const account = await signedInAccount(await cookies());
  if (!demo.success || !given.success || !account) return null;
  return accountStore().saveFeedback(
    account.user_id,
    demo.data,
    given.data.rating,
    given.data.comment || null,
  );
}
