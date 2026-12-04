"use server";

import { cookies, headers } from "next/headers";
import { z } from "zod";
import { createServiceClient } from "@/lib/supabase/server";
import { getReportWriterLimits } from "@/lib/report-writer/limits";
import { resetWizardMessages } from "@/lib/wizard-limit";
import { readWizardTotalCost } from "@/lib/wizard-usage";
import {
  ADMIN_COOKIE_NAME,
  ADMIN_SESSION_MAX_AGE_SECONDS,
  adminPasswordMatches,
  createAdminSessionValue,
  currentAdminSessionId,
} from "@/lib/admin/session";
import {
  signInRefusal,
  takeAdminSignInAttempt,
} from "@/lib/admin/sign-in-limit";
import { clientIp } from "@/lib/client-ip";
import {
  getMailConfig,
  sendApprovalEmail,
  type ApprovalEmailResult,
} from "@/lib/mail/approval-email";

export type AdminResult = {
  error?: string;
  success?: boolean;
  /** Set when the action approved someone: whether the approval e-mail went out. */
  email?: ApprovalEmailResult;
};

/**
 * Gate a mutating admin action. Returns an error `AdminResult` when the caller
 * is not an authenticated admin, or `null` when the action may proceed. An
 * allowed action is logged with the admin session it came from and the account
 * it changes, so a change can be traced to a sign-in until admins have named
 * accounts (lib/admin/session.ts).
 */
async function requireAdmin(
  action: string,
  userId: string,
  detail: string,
): Promise<AdminResult | null> {
  const session = await currentAdminSessionId();
  if (!session) {
    return { error: "Unauthorized" };
  }
  console.info(`[admin] ${action} user=${userId} ${detail} session=${session}`);
  return null;
}

const adminPasswordSchema = z.object({
  password: z.string().min(1, "Please enter the admin password."),
});

const updateStatusSchema = z.object({
  userId: z.string().uuid("Invalid user ID."),
  status: z.enum(["approved", "rejected"], {
    message: "Invalid status.",
  }),
});

export async function verifyAdminPassword(
  _prevState: AdminResult,
  formData: FormData,
): Promise<AdminResult> {
  const result = adminPasswordSchema.safeParse({
    password: formData.get("password"),
  });

  if (!result.success) {
    return { error: result.error.issues[0].message };
  }

  const { password } = result.data;

  if (!process.env.ADMIN_PASSWORD) {
    console.error("ADMIN_PASSWORD environment variable is not set");
    return { error: "Admin access is not configured." };
  }

  // Every attempt counts, before the password is looked at.
  const retryAt = await takeAdminSignInAttempt(clientIp(await headers()));
  if (retryAt !== null) {
    console.warn("[admin] sign-in refused: too many attempts");
    return { error: signInRefusal(retryAt) };
  }

  if (!adminPasswordMatches(password)) {
    console.warn("[admin] sign-in failed");
    return { error: "Invalid password." };
  }

  const sessionValue = createAdminSessionValue();
  if (!sessionValue) {
    return { error: "Admin access is not configured." };
  }

  const cookieStore = await cookies();
  cookieStore.set(ADMIN_COOKIE_NAME, sessionValue, {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "lax",
    maxAge: ADMIN_SESSION_MAX_AGE_SECONDS,
  });
  console.info(
    `[admin] signed in session=${sessionValue.split(".")[1].slice(0, 8)}`,
  );

  return { success: true };
}

export async function adminLogout(): Promise<void> {
  const cookieStore = await cookies();
  cookieStore.delete(ADMIN_COOKIE_NAME);
}

export async function updateAccessStatus(
  userId: string,
  status: "approved" | "rejected",
): Promise<AdminResult> {
  const result = updateStatusSchema.safeParse({ userId, status });
  if (!result.success) {
    return { error: result.error.issues[0].message };
  }

  const unauthorized = await requireAdmin(
    "set-status",
    result.data.userId,
    `status=${result.data.status}`,
  );
  if (unauthorized) return unauthorized;

  const supabase = createServiceClient();

  // The update changes only a row that is not yet in the new status and returns
  // it, so two admins approving at once send one e-mail, not two.
  const { data: changed, error } = await supabase
    .from("access_requests")
    .update({ status: result.data.status })
    .eq("user_id", result.data.userId)
    .neq("status", result.data.status)
    .select("email");

  if (error) {
    console.error("Failed to update access status:", error);
    return { error: "Failed to update status." };
  }

  const to = changed?.[0]?.email;
  if (result.data.status === "approved" && to) {
    const email = await sendApprovalEmail(to);
    console.info(`[admin] approval e-mail user=${result.data.userId} ${email}`);
    return { success: true, email };
  }

  return { success: true };
}

const resendSchema = z.object({ userId: z.string().uuid("Invalid user ID.") });

/** Send the approval e-mail again to an approved user. Admin-only. */
export async function resendApprovalEmail(
  userId: string,
): Promise<AdminResult> {
  const result = resendSchema.safeParse({ userId });
  if (!result.success) {
    return { error: result.error.issues[0].message };
  }

  const unauthorized = await requireAdmin(
    "resend-approval-email",
    result.data.userId,
    "",
  );
  if (unauthorized) return unauthorized;

  const { data } = await createServiceClient()
    .from("access_requests")
    .select("status, email")
    .eq("user_id", result.data.userId)
    .single();
  if (!data?.email || data.status !== "approved")
    return { error: "Only an approved user gets the e-mail." };

  const email = await sendApprovalEmail(data.email);
  console.info(`[admin] approval e-mail user=${result.data.userId} ${email}`);
  return { success: true, email };
}

/** Whether approving someone sends them an e-mail (MAIL_FROM is set). */
export async function approvalEmailEnabled(): Promise<boolean> {
  return getMailConfig() !== null;
}

const wizardAccessSchema = z.object({
  userId: z.string().uuid("Invalid user ID."),
  value: z.boolean(),
});

/**
 * Grant or revoke a single user's Solution Wizard beta access (the per-user
 * `wizard_access` flag). Admin-only; independent of the general approval status.
 */
export async function setWizardAccess(
  userId: string,
  value: boolean,
): Promise<AdminResult> {
  const result = wizardAccessSchema.safeParse({ userId, value });
  if (!result.success) {
    return { error: result.error.issues[0].message };
  }

  const unauthorized = await requireAdmin(
    "set-wizard-access",
    result.data.userId,
    `wizard_access=${result.data.value}`,
  );
  if (unauthorized) return unauthorized;

  const supabase = createServiceClient();

  const { error } = await supabase
    .from("access_requests")
    .update({ wizard_access: result.data.value })
    .eq("user_id", result.data.userId);

  if (error) {
    console.error("Failed to update wizard access:", error);
    return { error: "Failed to update wizard access." };
  }

  return { success: true };
}

const resetUsageSchema = z.object({
  userId: z.string().uuid("Invalid user ID."),
});

/** Reset a single user's Report Writer counter (count + tokens). Admin-only. */
export async function resetReportUsage(userId: string): Promise<AdminResult> {
  const result = resetUsageSchema.safeParse({ userId });
  if (!result.success) {
    return { error: result.error.issues[0].message };
  }

  const unauthorized = await requireAdmin(
    "reset-report-usage",
    result.data.userId,
    "reports_count=0",
  );
  if (unauthorized) return unauthorized;

  const supabase = createServiceClient();
  const { error } = await supabase
    .from("access_requests")
    .update({ reports_count: 0, report_tokens_used: 0 })
    .eq("user_id", result.data.userId);

  if (error) {
    console.error("Failed to reset report usage:", error);
    return { error: "Failed to reset usage." };
  }

  return { success: true };
}

/** Give one user today's first-wizard messages back. Admin-only. */
export async function resetWizardDay(userId: string): Promise<AdminResult> {
  const result = resetUsageSchema.safeParse({ userId });
  if (!result.success) {
    return { error: result.error.issues[0].message };
  }

  const unauthorized = await requireAdmin(
    "reset-wizard-day",
    result.data.userId,
    "",
  );
  if (unauthorized) return unauthorized;

  try {
    if (await resetWizardMessages(result.data.userId)) return { success: true };
    return { error: "Messages are not counted here." };
  } catch (error) {
    console.error(
      "Failed to reset the wizard's day:",
      error instanceof Error ? error.message : error,
    );
    return { error: "Failed to reset." };
  }
}

/**
 * Every user's estimated cost in the first wizard together, in US dollars; null
 * when it is not known or the caller is no admin.
 */
export async function getWizardTotalCost(): Promise<number | null> {
  if (!(await currentAdminSessionId())) return null;
  return readWizardTotalCost();
}

/** Expose the configured per-user report cap to the (client) admin dashboard. */
export async function getReportWriterMaxReports(): Promise<number> {
  return getReportWriterLimits().maxReports;
}

const limitOverrideSchema = z.object({
  userId: z.string().uuid("Invalid user ID."),
  // null = use the global default; a number sets this user's cap.
  // 1000000 is the UI's "Unlimited" sentinel.
  value: z.number().int().min(0).max(1_000_000).nullable(),
});

/**
 * Set (or clear) a single user's Report Writer cap override. `null` reverts the
 * user to the global `REPORT_WRITER_MAX_REPORTS` default. Admin-only. Used to
 * give demo/team accounts a high or unlimited allowance.
 */
export async function setReportLimitOverride(
  userId: string,
  value: number | null,
): Promise<AdminResult> {
  const result = limitOverrideSchema.safeParse({ userId, value });
  if (!result.success) {
    return { error: result.error.issues[0].message };
  }

  const unauthorized = await requireAdmin(
    "set-report-limit",
    result.data.userId,
    `report_limit_override=${result.data.value}`,
  );
  if (unauthorized) return unauthorized;

  const supabase = createServiceClient();
  const { error } = await supabase
    .from("access_requests")
    .update({ report_limit_override: result.data.value })
    .eq("user_id", result.data.userId);

  if (error) {
    console.error("Failed to set report limit override:", error);
    return { error: "Failed to set limit." };
  }

  return { success: true };
}
