import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  accessCacheMs,
  accessRequestsEnabled,
  forgetAccessReads,
  devAuthActive,
  hasWizardAccess,
  pendingHours,
  rowGrantsAccess,
  supabaseAuthEnabled,
  supabaseSettings,
  supabaseSignUpUrl,
} from "@/lib/supabase-auth";

const env = (vars: Record<string, string>) => vars as unknown as NodeJS.ProcessEnv;

/** A Supabase client whose access_requests query returns ``row`` (or ``error``). */
function client(row: unknown, error: unknown = null) {
  const query = {
    select: vi.fn(() => query),
    eq: vi.fn(() => query),
    maybeSingle: vi.fn(async () => ({ data: row, error })),
  };
  return { from: vi.fn(() => query), query };
}

/** The fake client stands in for the one query the check makes. */
const access = (c: unknown, user: Parameters<typeof hasWizardAccess>[1], e: NodeJS.ProcessEnv) =>
  hasWizardAccess(c as never, user, e);

const confirmed = { id: "u1", email: "ada@example.test", email_confirmed_at: "2026-11-20T10:00:00Z" };
const byRows = env({ WIZARD_SUPABASE_ACCESS: "access_requests" });

beforeEach(() => forgetAccessReads());

describe("supabase sign-in settings", () => {
  it("is on only with WIZARD_AUTH_MODE=supabase", () => {
    expect(supabaseAuthEnabled(env({ WIZARD_AUTH_MODE: " supabase " }))).toBe(true);
    expect(supabaseAuthEnabled(env({ WIZARD_AUTH_MODE: "proxy" }))).toBe(false);
    expect(supabaseAuthEnabled(env({}))).toBe(false);
  });

  it("turns the dev login off for an image built with it", () => {
    // DEV_AUTH comes from the build; in the test run it is off, so only the
    // Supabase mode's veto can be seen here.
    expect(devAuthActive(env({ WIZARD_AUTH_MODE: "supabase" }))).toBe(false);
  });

  it("reads the project at run time, before the build-time pair", () => {
    expect(
      supabaseSettings(
        env({
          WIZARD_SUPABASE_URL: "https://run.example.test",
          WIZARD_SUPABASE_KEY: "run-key",
          NEXT_PUBLIC_SUPABASE_URL: "https://build.example.test",
          NEXT_PUBLIC_SUPABASE_ANON_KEY: "build-key",
        }),
      ),
    ).toEqual({ url: "https://run.example.test", key: "run-key" });
    expect(
      supabaseSettings(
        env({ NEXT_PUBLIC_SUPABASE_URL: "https://build.example.test", NEXT_PUBLIC_SUPABASE_ANON_KEY: "k" }),
      ),
    ).toEqual({ url: "https://build.example.test", key: "k" });
    expect(supabaseSettings(env({ WIZARD_SUPABASE_URL: "https://run.example.test" }))).toBeNull();
  });

  it("links to the demo's sign-up, or to the address set, and to nothing else", () => {
    expect(supabaseSignUpUrl(env({}))).toBe("https://gaik-demo.2.rahtiapp.fi/sign-up");
    expect(supabaseSignUpUrl(env({ GAIK_DEMO_URL: "https://demo.example.test/" }))).toBe(
      "https://demo.example.test/sign-up",
    );
    expect(supabaseSignUpUrl(env({ GAIK_DEMO_URL: "https://host.example.test/demo" }))).toBe(
      "https://host.example.test/demo/sign-up",
    );
    expect(supabaseSignUpUrl(env({ WIZARD_SUPABASE_SIGNUP_URL: "https://x.example.test/join" }))).toBe(
      "https://x.example.test/join",
    );
    expect(supabaseSignUpUrl(env({ WIZARD_SUPABASE_SIGNUP_URL: "" }))).toBeNull();
    expect(supabaseSignUpUrl(env({ WIZARD_SUPABASE_SIGNUP_URL: "javascript:alert(1)" }))).toBeNull();
  });

  it("takes access from access_requests only when asked to", () => {
    expect(accessRequestsEnabled(byRows)).toBe(true);
    expect(accessRequestsEnabled(env({}))).toBe(false);
  });
});

describe("who may use the wizard", () => {
  it("a row lets its user in only once the demo has approved it", () => {
    const ada = "ada@example.test";
    expect(rowGrantsAccess({ status: "approved", email: ada }, ada)).toBe(true);
    expect(rowGrantsAccess({ status: "approved", wizard_access: true, email: ada }, ada)).toBe(true);
    // The demo's first-wizard grant opens nothing without approval.
    expect(rowGrantsAccess({ status: "pending", wizard_access: true, email: ada }, ada)).toBe(false);
    expect(rowGrantsAccess({ status: "rejected", wizard_access: true, email: ada }, ada)).toBe(false);
    expect(rowGrantsAccess({ status: "pending", wizard_access: false, email: ada }, ada)).toBe(false);
    expect(rowGrantsAccess(null, ada)).toBe(false);
  });

  it("an approval holds only for the address it was given to", async () => {
    const ada = "ada@example.test";
    expect(rowGrantsAccess({ status: "approved", email: " Ada@Example.test " }, ada)).toBe(true);
    expect(rowGrantsAccess({ status: "approved", email: "eve@example.test" }, ada)).toBe(false);
    expect(rowGrantsAccess({ status: "approved", email: null }, ada)).toBe(false);
    expect(rowGrantsAccess({ status: "approved" }, ada)).toBe(false);
    // An account that changed its address after approval is not let in under the new one.
    const c = client({ status: "approved", email: ada });
    expect(await access(c, { ...confirmed, email: "ada.new@example.test" }, byRows)).toBe(false);
    expect(c.query.select).toHaveBeenCalledWith("status, wizard_access, email");
  });

  it("lets in a confirmed account whose own row is approved", async () => {
    const c = client({ email: "ada@example.test", status: "approved", wizard_access: false });
    expect(await access(c, confirmed, byRows)).toBe(true);
    expect(c.from).toHaveBeenCalledWith("access_requests");
    expect(c.query.eq).toHaveBeenCalledWith("user_id", "u1");
  });

  it("refuses a pending account, a missing row and a row it cannot read", async () => {
    expect(await access(client({ status: "pending" }), confirmed, byRows)).toBe(false);
    expect(await access(client(null), confirmed, byRows)).toBe(false);
    expect(
      await access(client({ email: "ada@example.test", status: "approved" }, { message: "denied" }), confirmed, byRows),
    ).toBe(false);
  });

  it("refuses an address that is not confirmed, whatever its row says", async () => {
    const c = client({ email: "ada@example.test", status: "approved" });
    expect(await access(c, { ...confirmed, email_confirmed_at: null }, byRows)).toBe(false);
    expect(c.from).not.toHaveBeenCalled();
  });

  it("without access_requests only the listed addresses get in", async () => {
    const c = client({ email: "ada@example.test", status: "approved" });
    expect(await access(c, confirmed, env({}))).toBe(false);
    expect(
      await access(c, confirmed, env({ WIZARD_ALLOWED_EMAILS: "ada@example.test" })),
    ).toBe(true);
    expect(c.from).not.toHaveBeenCalled();
  });

  it("refuses when the query throws", async () => {
    const broken = {
      from: () => {
        throw new Error("network");
      },
    };
    expect(await access(broken as never, confirmed, byRows)).toBe(false);
  });
});

describe("a waiting account's time in the wizard (WIZARD_SUPABASE_PENDING_HOURS)", () => {
  const SIGNED_UP = Date.parse("2026-12-01T08:00:00Z");
  const HOUR = 3_600_000;
  const ada = { ...confirmed, created_at: "2026-12-01T08:00:00Z" };
  const pending = { status: "pending", wizard_access: false, email: "ada@example.test" };
  const open = env({ WIZARD_SUPABASE_ACCESS: "access_requests", WIZARD_SUPABASE_PENDING_HOURS: "48" });
  const at = (row: unknown, now: number, user: unknown = ada, e = open, error: unknown = null) => {
    forgetAccessReads();
    return hasWizardAccess(client(row, error) as never, user as never, e, now);
  };

  it("is off unless it is a whole number above 0", () => {
    expect(pendingHours(env({}))).toBe(0);
    for (const value of ["", "0", "-5", "1.5", "48h", "soon", "Infinity"])
      expect(pendingHours(env({ WIZARD_SUPABASE_PENDING_HOURS: value }))).toBe(0);
    expect(pendingHours(env({ WIZARD_SUPABASE_PENDING_HOURS: " 48 " }))).toBe(48);
    // A slip of the keyboard does not open it for years.
    for (const value of ["721", "4800000", "9".repeat(400)])
      expect(pendingHours(env({ WIZARD_SUPABASE_PENDING_HOURS: value }))).toBe(720);
  });

  it("lets a pending account in until the hours have passed, and not after", async () => {
    expect(await at(pending, SIGNED_UP)).toBe(true);
    expect(await at(pending, SIGNED_UP + 48 * HOUR - 1)).toBe(true);
    expect(await at(pending, SIGNED_UP + 48 * HOUR)).toBe(false);
  });

  it("refuses a pending account while it is off", async () => {
    expect(await at(pending, SIGNED_UP, ada, byRows)).toBe(false);
    expect(
      await at(pending, SIGNED_UP, ada, env({ WIZARD_SUPABASE_PENDING_HOURS: "48" })),
    ).toBe(false);
  });

  it("opens nothing for a rejected, missing or unreadable row", async () => {
    expect(await at({ ...pending, status: "rejected" }, SIGNED_UP)).toBe(false);
    expect(await at({ ...pending, status: null }, SIGNED_UP)).toBe(false);
    expect(await at(null, SIGNED_UP)).toBe(false);
    expect(await at(pending, SIGNED_UP, ada, open, { message: "denied" })).toBe(false);
  });

  it("needs a confirmed address, the row's own address and a known sign-up time", async () => {
    expect(await at(pending, SIGNED_UP, { ...ada, email_confirmed_at: null })).toBe(false);
    expect(await at(pending, SIGNED_UP, { ...ada, email: "ada.new@example.test" })).toBe(false);
    expect(await at(pending, SIGNED_UP, { ...ada, created_at: undefined })).toBe(false);
    expect(await at(pending, SIGNED_UP, { ...ada, created_at: "yesterday" })).toBe(false);
  });

  it("an approved account stays in after the hours", async () => {
    expect(await at({ ...pending, status: "approved" }, SIGNED_UP + 1000 * HOUR)).toBe(true);
  });

  it("is kept like an approval, but never past its own end", async () => {
    forgetAccessReads();
    const c = client(pending);
    const nearEnd = SIGNED_UP + 48 * HOUR - 10_000;
    expect(await hasWizardAccess(c as never, ada, open, nearEnd)).toBe(true);
    expect(await hasWizardAccess(c as never, ada, open, nearEnd + 9_000)).toBe(true);
    expect(c.from).toHaveBeenCalledTimes(1);
    expect(await hasWizardAccess(c as never, ada, open, nearEnd + 10_000)).toBe(false);
  });
});

describe("an approval is taken as read for a while", () => {
  const T0 = 1_700_000_000_000;

  it("asks the demo once, then again after the time", async () => {
    const c = client({ email: "ada@example.test", status: "approved" });
    expect(await hasWizardAccess(c as never, confirmed, byRows, T0)).toBe(true);
    expect(await hasWizardAccess(c as never, confirmed, byRows, T0 + 59_000)).toBe(true);
    expect(c.from).toHaveBeenCalledTimes(1);
    expect(await hasWizardAccess(c as never, confirmed, byRows, T0 + 61_000)).toBe(true);
    expect(c.from).toHaveBeenCalledTimes(2);
  });

  it("keeps no refusal, so an approval is seen at once", async () => {
    const waiting = client({ status: "pending" });
    expect(await hasWizardAccess(waiting as never, confirmed, byRows, T0)).toBe(false);
    const approved = client({ email: "ada@example.test", status: "approved" });
    expect(await hasWizardAccess(approved as never, confirmed, byRows, T0 + 1_000)).toBe(true);
    expect(approved.from).toHaveBeenCalledTimes(1);
  });

  it("still needs a confirmed address, and keeps nothing with the time set to 0", async () => {
    const c = client({ email: "ada@example.test", status: "approved" });
    await hasWizardAccess(c as never, confirmed, byRows, T0);
    expect(
      await hasWizardAccess(c as never, { ...confirmed, email_confirmed_at: null }, byRows, T0),
    ).toBe(false);
    forgetAccessReads();
    const off = env({ WIZARD_SUPABASE_ACCESS: "access_requests", WIZARD_SUPABASE_ACCESS_CACHE_S: "0" });
    await hasWizardAccess(c as never, confirmed, off, T0);
    await hasWizardAccess(c as never, confirmed, off, T0);
    expect(c.from).toHaveBeenCalledTimes(3);
  });

  it("reads the time from the environment within bounds", () => {
    expect(accessCacheMs(env({}))).toBe(60_000);
    expect(accessCacheMs(env({ WIZARD_SUPABASE_ACCESS_CACHE_S: "30" }))).toBe(30_000);
    expect(accessCacheMs(env({ WIZARD_SUPABASE_ACCESS_CACHE_S: "99999" }))).toBe(3_600_000);
    expect(accessCacheMs(env({ WIZARD_SUPABASE_ACCESS_CACHE_S: "-1" }))).toBe(60_000);
    expect(accessCacheMs(env({ WIZARD_SUPABASE_ACCESS_CACHE_S: "soon" }))).toBe(60_000);
  });
});
