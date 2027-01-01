"use server";

import { redirect } from "next/navigation";
import { endSession } from "@/lib/accounts/sign-out";

export async function signOut(): Promise<void> {
  redirect(await endSession());
}
