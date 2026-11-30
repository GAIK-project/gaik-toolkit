import { createAgentUIStreamResponse, smoothStream } from "ai";
import { NextRequest, NextResponse } from "next/server";
import {
  createHelpdeskAgent,
  helpdeskConfigured,
} from "@/lib/helpdesk-chatbot/agent";
import { getHelpdeskExample } from "@/lib/helpdesk-chatbot/examples";
import { conversationFromBrowser } from "@/lib/helpdesk-chatbot/messages";
import {
  OWN_ID,
  parseOwnKnowledge,
} from "@/lib/helpdesk-chatbot/own-knowledge";
import { clientIp } from "@/lib/client-ip";
import { checkRequestLimits } from "@/lib/rate-limit";
import { ADMIN_COOKIE_NAME, isModelStaff } from "@/lib/model-tier";
import {
  type AccessState,
  getAccessState,
  withSessionCookies,
} from "@/lib/supabase/proxy";
import { accessRefusal } from "@/lib/api-access";
import { takeTrialRun } from "@/lib/trial";

/**
 * Helpdesk Chatbot demo. The only demo whose model runs in Next.js rather than
 * the FastAPI backend, so proxy.ts leaves it to this handler, which applies the
 * same rules: a signed-in, approved user (or a pending one within the trial
 * allowance) and the rate limit.
 */
export const maxDuration = 60;

const MAX_MESSAGES = 40;
// A request about the user's own documents carries them too (up to 150,000
// characters of text), so it may be larger than one about an example.
const MAX_BODY_BYTES = 400_000;

export async function POST(request: NextRequest) {
  // The rate limit comes before the trial run, so a refused request spends
  // none. While the configured Redis does not answer, it refuses (503).
  let access: AccessState | undefined;
  const accessState = async () => (access ??= await getAccessState(request));
  const limited = await checkRequestLimits(
    clientIp(request.headers),
    async () => (await accessState()).userId,
    "Too many requests. Try again in a minute.",
    "[helpdesk-chat]",
    "helpdesk:",
  );
  if (limited) {
    // Reading the user may have refreshed the session: the browser keeps it.
    return withSessionCookies(
      NextResponse.json(
        { error: limited.error },
        { status: limited.status, headers: limited.headers },
      ),
      access,
    );
  }

  const state = await accessState();
  const refusal = await accessRefusal(state, takeTrialRun);
  if (refusal) {
    return NextResponse.json(
      { error: refusal.error },
      { status: refusal.status },
    );
  }
  if (!helpdeskConfigured()) {
    return NextResponse.json(
      { error: "The chatbot is not configured." },
      { status: 503 },
    );
  }

  if (Number(request.headers.get("content-length") ?? 0) > MAX_BODY_BYTES) {
    return NextResponse.json(
      { error: "The conversation is too long. Start a new one." },
      { status: 413 },
    );
  }

  let messages: unknown;
  let exampleId: unknown;
  let ownKnowledge: unknown;
  try {
    ({
      messages,
      example: exampleId,
      knowledge: ownKnowledge,
    } = await request.json());
  } catch {
    return NextResponse.json({ error: "Invalid request." }, { status: 400 });
  }
  // An example is named by id and its knowledge comes from the server. The
  // user's own documents come in the request, so they are validated, and only
  // their content is used: what steers the assistant is set on the server.
  const knowledge =
    exampleId === OWN_ID
      ? parseOwnKnowledge(ownKnowledge)
      : getHelpdeskExample(exampleId)?.knowledge;
  if (!knowledge || !Array.isArray(messages) || messages.length === 0) {
    return NextResponse.json({ error: "Invalid request." }, { status: 400 });
  }
  if (messages.length > MAX_MESSAGES) {
    return NextResponse.json(
      { error: "The conversation is too long. Start a new one." },
      { status: 413 },
    );
  }
  // Only the user's and the assistant's turns, with the parts the chat writes:
  // what steers the assistant is set here, not in the request.
  const conversation = conversationFromBrowser(messages);
  if (!conversation) {
    return NextResponse.json({ error: "Invalid request." }, { status: 400 });
  }

  return createAgentUIStreamResponse({
    // Whatever this returns reaches the browser: log the provider error here
    // and send a fixed sentence, never error.message.
    onError: (error) => {
      console.error("[helpdesk-chat]", error);
      return "The assistant could not answer. Please try again.";
    },
    agent: createHelpdeskAgent(
      knowledge,
      isModelStaff(
        state.email,
        request.cookies.get(ADMIN_COOKIE_NAME)?.value,
        state.approved,
      ),
    ),
    uiMessages: conversation,
    abortSignal: request.signal,
    // Rahti does not enforce maxDuration, so bound the call here.
    timeout: { totalMs: maxDuration * 1000, toolMs: 10_000 },
    experimental_transform: smoothStream({ chunking: "word", delayInMs: 10 }),
  });
}
