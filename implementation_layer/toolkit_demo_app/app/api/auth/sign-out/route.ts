import { NextResponse } from "next/server";
import { endSession } from "@/lib/accounts/sign-out";

export async function POST() {
  return NextResponse.json({ redirectTo: await endSession() });
}
