import { afterAll, beforeAll, expect, test } from "bun:test";
import { createHash } from "node:crypto";
import { SignJWT, exportJWK, generateKeyPair } from "jose";
import {
  UNREACHABLE,
  attemptCookie,
  keycloakAnswers,
  keycloakPrompt,
  keycloakSettings,
  keycloakSignInUrl,
  keycloakSignOutUrl,
  keycloakUser,
  newSignInAttempt,
  readAttempt,
  userOf,
  writeAttempt,
} from "./keycloak";

const ON = {
  KEYCLOAK_REALM_URL: "https://keycloak.example.org/realms/gaik/",
  KEYCLOAK_CLIENT_SECRET: "test-secret",
  DEMO_PUBLIC_URL: "https://demo.example.org/",
};

test("the settings need both addresses and the secret, over https except on this computer", () => {
  expect(keycloakSettings(ON)).toEqual({
    realmUrl: "https://keycloak.example.org/realms/gaik",
    publicUrl: "https://demo.example.org",
    clientId: "gaik-demo",
    clientSecret: "test-secret",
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
    { KEYCLOAK_CLIENT_SECRET: " " },
  ])
    expect(keycloakSettings({ ...ON, ...wrong })).toBeNull();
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

test("only a sign-in after signing out asks for the password again", () => {
  expect(keycloakPrompt(null, false)).toBeUndefined();
  expect(keycloakPrompt("0", false)).toBeUndefined();
  expect(keycloakPrompt(null, true)).toBe("login");
  expect(keycloakPrompt("1", false)).toBe("create");
  expect(keycloakPrompt("1", true)).toBe("create");
});

test("an attempt goes through its cookie and sends only the verifier's hash", () => {
  const attempt = newSignInAttempt();
  expect(readAttempt(writeAttempt(attempt))).toEqual(attempt);
  expect(newSignInAttempt().state).not.toBe(attempt.state);
  const url = keycloakSignInUrl(keycloakSettings(ON)!, attempt, "login");
  expect(url).not.toContain(attempt.verifier);
  const sent = new URL(url).searchParams;
  expect(sent.get("code_challenge")).toBe(
    createHash("sha256").update(attempt.verifier).digest("base64url"),
  );
  expect(sent.get("code_challenge_method")).toBe("S256");
  expect(sent.get("redirect_uri")).toBe(
    "https://demo.example.org/api/auth/callback",
  );
  expect(sent.get("prompt")).toBe("login");
});

test("a state that is none of ours names no cookie", () => {
  expect(attemptCookie(newSignInAttempt().state)).toMatch(
    /^gaik-sign-in-[\w-]{16}$/,
  );
  for (const state of [null, "", "short", `${"a".repeat(42)};`])
    expect(attemptCookie(state)).toBeNull();
  for (const value of [undefined, "", "a", "a.b", ".."])
    expect(readAttempt(value)).toBeNull();
});

test("an account without a confirmed address is not let in", () => {
  const claims = { sub: "k1", email: "Ava@Example.org", name: " Ava Johnson " };
  expect(userOf({ ...claims, email_verified: true })).toEqual({
    sub: "k1",
    email: "ava@example.org",
    name: "Ava Johnson",
  });
  for (const wrong of [
    {},
    { email_verified: false },
    { email_verified: "true" },
    { email_verified: true, email: " " },
    { email_verified: true, email: undefined },
  ])
    expect(() => userOf({ ...claims, ...wrong })).toThrow("unconfirmed");
});

// A Keycloak of our own on this computer, which answers with the token a test sets.
const attempt = newSignInAttempt();
let server: ReturnType<typeof Bun.serve>;
let settings: NonNullable<ReturnType<typeof keycloakSettings>>;
let answer: () => Response | Promise<Response>;
let asked: URLSearchParams;
let sign: (
  claims?: Record<string, unknown>,
  how?: {
    issuer?: string;
    audience?: string;
    exp?: string;
    otherKey?: boolean;
  },
) => Promise<string>;

beforeAll(async () => {
  const keys = await generateKeyPair("RS256");
  const others = await generateKeyPair("RS256");
  const jwk = { ...(await exportJWK(keys.publicKey)), kid: "k", alg: "RS256" };
  server = Bun.serve({
    port: 0,
    async fetch(request) {
      if (request.url.endsWith("/certs")) return Response.json({ keys: [jwk] });
      asked = new URLSearchParams(await request.text());
      return answer();
    },
  });
  settings = keycloakSettings({
    ...ON,
    KEYCLOAK_REALM_URL: `http://localhost:${server.port}/realms/gaik`,
  })!;
  sign = (claims = {}, how = {}) =>
    new SignJWT({
      nonce: attempt.nonce,
      email: "ava@example.org",
      email_verified: true,
      ...claims,
    })
      .setProtectedHeader({ alg: "RS256", kid: "k" })
      .setSubject("k1")
      .setIssuedAt()
      .setIssuer(how.issuer ?? settings.realmUrl)
      .setAudience(how.audience ?? "gaik-demo")
      .setExpirationTime(how.exp ?? "1m")
      .sign((how.otherKey ? others : keys).privateKey);
});
afterAll(() => server.stop(true));

test("a code is traded for the user of a checked token", async () => {
  const token = await sign();
  answer = () => Response.json({ id_token: token });
  expect(await keycloakUser(settings, attempt, "the-code")).toEqual({
    sub: "k1",
    email: "ava@example.org",
    name: null,
  });
  expect(asked.get("code")).toBe("the-code");
  expect(asked.get("code_verifier")).toBe(attempt.verifier);
});

test("any other token is refused", async () => {
  const unsigned = `${btoa('{"alg":"none"}')}.${(await sign()).split(".")[1]}.`;
  const tokens = [
    await sign({ nonce: "another" }),
    await sign({ nonce: undefined }),
    await sign({ azp: "another-client" }),
    await sign({}, { issuer: "https://elsewhere.example.org/realms/gaik" }),
    await sign({}, { audience: "another-client" }),
    await sign({}, { exp: "-1m" }),
    await sign({}, { otherKey: true }),
    unsigned,
    undefined,
  ];
  for (const id_token of tokens) {
    answer = () => Response.json({ id_token });
    await expect(keycloakUser(settings, attempt, "c")).rejects.toThrow();
  }
  answer = () => Response.json({ error: "invalid_grant" }, { status: 400 });
  await expect(keycloakUser(settings, attempt, "c")).rejects.toThrow(
    "token_400",
  );
});

test("a Keycloak that does not answer is told apart from a refusal", async () => {
  answer = () => new Response("", { status: 503 });
  await expect(keycloakUser(settings, attempt, "c")).rejects.toThrow(
    UNREACHABLE,
  );
  const down = { ...settings, realmUrl: "http://localhost:1/realms/gaik" };
  await expect(keycloakUser(down, attempt, "c")).rejects.toThrow(UNREACHABLE);
  expect(await keycloakAnswers(down)).toBe(false);
  answer = () => new Response("{}");
  expect(await keycloakAnswers(settings)).toBe(true);
});

test("keys that cannot be fetched are an outage too", async () => {
  const token = await sign();
  const half = Bun.serve({
    port: 0,
    fetch: (request) => {
      if (!request.url.endsWith("/certs"))
        queueMicrotask(() => void half.stop());
      return Response.json({ id_token: token });
    },
  });
  const own = {
    ...settings,
    realmUrl: `http://localhost:${half.port}/realms/gaik`,
  };
  await expect(keycloakUser(own, attempt, "c")).rejects.toThrow(UNREACHABLE);
});
