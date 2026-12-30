import { afterEach, beforeEach, expect, test } from "bun:test";
import { NextRequest, NextResponse } from "next/server";
import { ACTIVE_COOKIE, limitIdleSession } from "./session-limits";

const SESSION = "sb-ref-auth-token.0=a; sb-ref-auth-token.1=b";
const before = process.env.KEYCLOAK_REALM_URL;
beforeEach(() => {
  process.env.KEYCLOAK_REALM_URL = "https://keycloak.example.org/realms/gaik";
});
afterEach(() => {
  if (before === undefined) delete process.env.KEYCLOAK_REALM_URL;
  else process.env.KEYCLOAK_REALM_URL = before;
});

function run(cookie: string, path = "/") {
  const request = new NextRequest(`https://demo.example.org${path}`, {
    headers: { cookie },
  });
  const finish = limitIdleSession(request);
  const response = NextResponse.next();
  finish(response);
  return {
    sent: request.cookies.getAll().map(({ name }) => name),
    set: response.cookies
      .getAll()
      .map(({ name, value, maxAge }) => ({ name, value, maxAge })),
  };
}

test("a session in use goes on and its 8 hours start again", () => {
  const { sent, set } = run(`${SESSION}; ${ACTIVE_COOKIE}=1`);
  expect(sent).toContain("sb-ref-auth-token.0");
  expect(set).toEqual([{ name: ACTIVE_COOKIE, value: "1", maxAge: 28800 }]);
});

test("an idle session is taken off the request and out of the browser", () => {
  const { sent, set } = run(`${SESSION}; theme=dark`);
  expect(sent).toEqual(["theme"]);
  expect(set.map(({ name, value }) => [name, value])).toEqual([
    ["sb-ref-auth-token.0", ""],
    ["sb-ref-auth-token.1", ""],
  ]);
});

test("a returning sign-in keeps its code verifier and its new cookies", () => {
  const verifier = "sb-ref-auth-token-code-verifier";
  const { sent, set } = run(`${SESSION}; ${verifier}=v`, "/api/auth/callback");
  expect(sent).toEqual([verifier]);
  expect(set).toEqual([]);
});

test("without a session, or without Keycloak, nothing changes", () => {
  expect(run("theme=dark").set).toEqual([]);
  delete process.env.KEYCLOAK_REALM_URL;
  const { sent, set } = run(SESSION);
  expect(sent).toHaveLength(2);
  expect(set).toEqual([]);
});
