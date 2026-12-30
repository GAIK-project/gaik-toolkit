import { expect, spyOn, test } from "bun:test";
import {
  keycloakEnabled,
  keycloakPrompt,
  keycloakSignInTime,
  keycloakSettings,
  keycloakSignOutUrl,
  sessionCounts,
} from "./keycloak";
import { ensureAccessRequest } from "./queries/access-request";
import { logSignInProblem, signInProblemMessage } from "./sign-in-errors";

const ON = {
  KEYCLOAK_REALM_URL: "https://keycloak.example.org/realms/gaik/",
  DEMO_PUBLIC_URL: "https://demo.example.org/",
};
const token = (payload: unknown) =>
  `h.${Buffer.from(JSON.stringify(payload)).toString("base64url")}.s`;
const NOW = Math.floor(Date.now() / 1000);
const OAUTH = token({ amr: [{ method: "oauth", timestamp: NOW }] });
const PASSWORD = token({ amr: [{ method: "password", timestamp: 1 }] });
const LINKED = {
  identities: [{ provider: "email" }, { provider: "keycloak" }],
};

test("unset, the demo keeps its own sign-in", () => {
  for (const env of [{}, { KEYCLOAK_REALM_URL: " " }]) {
    expect(keycloakEnabled(env)).toBe(false);
    expect(keycloakSettings(env)).toBeNull();
    expect(sessionCounts({ identities: [] }, PASSWORD, env)).toBe(true);
  }
});

test("the settings need both addresses, over https except on this computer", () => {
  expect(keycloakSettings(ON)).toEqual({
    realmUrl: "https://keycloak.example.org/realms/gaik",
    publicUrl: "https://demo.example.org",
    clientId: "gaik-demo",
  });
  expect(
    keycloakSettings({ ...ON, DEMO_PUBLIC_URL: "http://localhost:3000" })
      ?.publicUrl,
  ).toBe("http://localhost:3000");
  for (const wrong of [
    { DEMO_PUBLIC_URL: "" },
    { DEMO_PUBLIC_URL: "http://demo.example.org" },
    { KEYCLOAK_REALM_URL: "http://keycloak.example.org/realms/gaik" },
    { KEYCLOAK_REALM_URL: "keycloak.example.org" },
  ])
    expect(keycloakSettings({ ...ON, ...wrong })).toBeNull();
});

test("a wrong setting does not bring the old sign-in back", () => {
  const env = { ...ON, DEMO_PUBLIC_URL: "" };
  expect(keycloakEnabled(env)).toBe(true);
  expect(sessionCounts(LINKED, PASSWORD, env)).toBe(false);
});

test("signing out ends the Keycloak session and comes back to the demo", () => {
  const url = new URL(keycloakSignOutUrl(keycloakSettings(ON)!));
  expect(url.origin + url.pathname).toBe(
    "https://keycloak.example.org/realms/gaik/protocol/openid-connect/logout",
  );
  expect(Object.fromEntries(url.searchParams)).toEqual({
    client_id: "gaik-demo",
    post_logout_redirect_uri: "https://demo.example.org/sign-in",
  });
});

test("with Keycloak on, only a session from a Keycloak sign-in counts", () => {
  expect(sessionCounts(LINKED, OAUTH, ON)).toBe(true);
  // The old password still works against Supabase itself, on a linked account too.
  expect(sessionCounts(LINKED, PASSWORD, ON)).toBe(false);
  expect(
    sessionCounts({ identities: [{ provider: "email" }] }, OAUTH, ON),
  ).toBe(false);
  const broken = [
    undefined,
    "",
    "a.b.c",
    token({}),
    token({ amr: 1 }),
    token({ amr: ["oauth", null] }),
    token({ amr: [{ method: "oauth" }] }),
  ];
  for (const value of broken) {
    expect(keycloakSignInTime(value)).toBeNull();
    expect(sessionCounts(LINKED, value, ON)).toBe(false);
  }
});

test("a sign-in lasts 12 hours", () => {
  const at = (hours: number) => (NOW + hours * 3600) * 1000;
  expect(sessionCounts(LINKED, OAUTH, ON, at(11.9))).toBe(true);
  expect(sessionCounts(LINKED, OAUTH, ON, at(12))).toBe(false);
  expect(sessionCounts(LINKED, OAUTH, {}, at(500))).toBe(true);
});

function requests(rows: { status: string }[], failure?: { code: string }) {
  const made: Record<string, unknown>[] = [];
  const service = {
    from: () => ({
      select: () => ({
        eq: () => ({
          limit: async () => ({ data: rows, error: failure ?? null }),
        }),
      }),
      insert: async (row: Record<string, unknown>) => {
        made.push(row);
        return { error: null };
      },
    }),
  };
  return { made, service: service as never };
}
const USER = {
  id: "u1",
  email: "ava@example.org",
  user_metadata: { full_name: " Ava Johnson " },
};

test("an existing access request is kept as it is", async () => {
  for (const status of ["approved", "pending", "rejected"] as const) {
    const { made, service } = requests([{ status }]);
    expect(await ensureAccessRequest(service, USER)).toBe(status);
    expect(made).toEqual([]);
  }
});

test("a new account gets a pending request, never an approved one", async () => {
  const { made, service } = requests([]);
  expect(await ensureAccessRequest(service, USER)).toBe("pending");
  expect(made).toEqual([
    {
      user_id: "u1",
      email: "ava@example.org",
      full_name: "Ava Johnson",
      status: "pending",
    },
  ]);
});

test("an account without an address gets no request", async () => {
  for (const email of [undefined, ""]) {
    const { made, service } = requests([{ status: "approved" }]);
    expect(await ensureAccessRequest(service, { ...USER, email })).toBe(
      "no_address",
    );
    expect(made).toEqual([]);
  }
});

test("a request that cannot be read is not made again", async () => {
  const log = spyOn(console, "error").mockImplementation(() => {});
  const { made, service } = requests([], { code: "57014" });
  expect(await ensureAccessRequest(service, USER)).toBeNull();
  expect(made).toEqual([]);
  log.mockRestore();
});

test("the page and the log take only known problems", () => {
  expect(signInProblemMessage("rejected")).toContain("not approved");
  expect(signInProblemMessage("unconfirmed")).toContain("Confirm your e-mail");
  expect(signInProblemMessage("no_address")).toContain("Contact the GAIK team");
  expect(signInProblemMessage("<b>")).toBeNull();
  const log = spyOn(console, "warn").mockImplementation(() => {});
  logSignInProblem("bad\nline");
  expect(log).toHaveBeenCalledWith(
    "[auth] GAIK account sign-in failed: unknown",
  );
  log.mockRestore();
});

test("only a sign-in after signing out asks for the password again", () => {
  expect(keycloakPrompt(null, false)).toBeUndefined();
  expect(keycloakPrompt("0", false)).toBeUndefined();
  expect(keycloakPrompt(null, true)).toBe("login");
  expect(keycloakPrompt("1", false)).toBe("create");
  expect(keycloakPrompt("1", true)).toBe("create");
});
