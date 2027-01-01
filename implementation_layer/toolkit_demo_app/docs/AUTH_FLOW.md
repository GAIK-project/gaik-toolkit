# Authentication Flow

This document describes the authentication and access control system for the GAIK Toolkit demo application.

## Overview

The demo uses a two-step access model:

1. **User Registration** - Users sign up and request access. While the request
   is pending they can try the demos on a small trial allowance.
2. **Admin Approval** - An admin approves or rejects the request in `/admin`.
   Approving it e-mails the user that their access is approved.

Anyone can browse the pages; running a demo needs an account.

## Sign-in with the GAIK account

Users sign in on GAIK's own Keycloak, with the account the Solution Wizard uses.
Keycloak has the passwords and confirms the e-mail addresses. The demo keeps the
rest in its own Postgres database: accounts, approvals, sign-in sessions and
feedback (`lib/accounts`).

1. `/sign-in` and `/sign-up` lead to `/api/auth/keycloak`, which sends the browser
   to Keycloak's sign-in page or its page for a new account (the authorization
   code flow with PKCE, `lib/keycloak.ts`).
2. Keycloak sends the browser back to `/api/auth/callback` with a one-time code.
   The server trades it for the ID token and checks the token's signature, issuer,
   audience, time and nonce. An account whose address is not confirmed is not let
   in.
3. The server finds the user's account (`accountFor` in `lib/accounts/store.ts`):
   - the one tied to this Keycloak user; or
   - one brought from an earlier sign-in service with the same address, which is
     tied to this Keycloak user now; or
   - a new one, with the status `pending`.
4. The browser gets a session cookie and goes to the demo, or to
   `/access-pending` when the account waits and the trial is off or over. A
   rejected account gets no session, and the sign-in page says so.

An approval in the demo does not open the Solution Wizard: that is a group in
Keycloak.

**Sessions.** The cookie `gaik-session` holds a random token, and the database only
its hash. A session ends at sign-out, after 8 hours without use and 12 hours in all,
as in GAIK's realm. An open `/access-pending` page reloads itself and so counts as
use: there only the 12 hours apply. An approval, a rejection or a changed grant
reaches an open session at its next request. While the database does not answer,
nobody is signed in: the pages stay open to read and runs are refused. A session
signed out of during such an outage ends by its time limits.

**Signing out** ends the Keycloak session as well. Keycloak asks the user to
confirm it. The next sign-in in the same browser asks for the password, so a user
who leaves that question unanswered does not leave the demo open to the next
person at the computer (`lib/ask-password.ts`). Keycloak then shows the earlier
user's address: the button beside it (Restart login) signs that user out and lets
another one in.

A sign-in that came to nothing is logged as
`[auth] GAIK account sign-in failed: <code>`, without the address.

### Setting it up

1. **Keycloak:** a confidential client `gaik-demo` with the standard flow and PKCE
   (S256) required. The wizard's `deploy/keycloak/deploy.sh add-client` makes it; its
   README says how. Its redirect address is `https://<demo>/api/auth/callback` and its
   post-logout redirect address `https://<demo>/sign-in`. Turn on e-mail
   verification in the realm.
2. **The database:** one of its own, with a role of its own. Do not use the API's
   `DATABASE_URL`: the Postgres agent runs model-written SQL there.

   ```sql
   create role gaik_demo_accounts login password '<a long random password>';
   create database gaik_demo_accounts owner gaik_demo_accounts;
   revoke connect on database gaik_demo_accounts from public;
   ```

   Then make the tables: `ACCOUNTS_DATABASE_URL=... bun scripts/accounts-db.ts`.
   Include the database in your backups: it is the only place the approvals are.
3. **The demo:** set `ACCOUNTS_DATABASE_URL`, `KEYCLOAK_REALM_URL`,
   `KEYCLOAK_CLIENT_SECRET`, `DEMO_PUBLIC_URL` and, when it is not `gaik-demo`,
   `KEYCLOAK_CLIENT_ID`. Without them the pages are open to read and nobody can
   sign in.

### Bringing accounts from an earlier sign-in service

`scripts/import-accounts.ts` takes an export of the old accounts and feedback and a
list of the addresses to bring. User ids, approvals, grants, report counts and
feedback stay as they were. It runs in one transaction, reads every row back and
compares it, and without `--write` takes everything back:

```bash
ACCOUNTS_DATABASE_URL=... bun scripts/import-accounts.ts export.json addresses.txt
ACCOUNTS_DATABASE_URL=... bun scripts/import-accounts.ts export.json addresses.txt --write
```

Bring the accounts before the demo opens: an address that has an account here
already is refused. Make the users' Keycloak accounts with the same addresses, and
let each user set a password from the link they get. Both files hold personal data:
keep them out of the repository and delete them when the move is accepted.

**Going back** means the earlier version of the demo with its earlier settings. What
happened here since the move, such as new accounts and approvals, stays here.

## Running demos

Pages are open to read. `proxy.ts` is the only auth layer in front of the
FastAPI backend: every state-changing request needs a signed-in, approved user
(`lib/api-access.ts`), or a pending one within the trial allowance. Report
Writer, the helpdesk and the AI Act screening have their own route gates with
the same rules.

### Trial allowance

A pending user can run demos at once, counted in Upstash Redis on the server
(`lib/trial.ts`; without Redis the trial is off and pending users wait):

| Variable | Default | What it limits |
| --- | --- | --- |
| `TRIAL_RUNS_PER_DAY` | 30 | Runs one pending user may make per day |
| `TRIAL_RUNS_PER_DAY_TOTAL` | 300 | Runs all pending users together may make per day, the ceiling on what open sign-up can cost |
| `TRIAL_REPORTS` | 1 | Finished reports a pending user may write |
| `TRIAL_HOURS` | 72 | Hours after sign-up the trial lasts; `0` keeps it until approval |

Pending users get the open models only (`lib/model-tier.ts`), whatever their
address. A demo page tells them they are on trial
access, how many runs a day they have and for how long. After `TRIAL_HOURS` a
pending account's runs are refused with "Your trial has ended. Running demos
opens when your account is approved." and the page shows view only until an
admin approves it. The time counts from the account's `created_at`.

## Admin Dashboard

### Access

1. Visit `/admin`
2. Enter the admin password (configured via `ADMIN_PASSWORD` env var)
3. Session is stored in an HTTP-only cookie for 8 hours

### Features

- View all access requests, pending first
- Approve a pending request: the user can run demos, and gets the approval
  e-mail when `MAIL_FROM` is set (below)
- Reject a pending request (user cannot run demos)
- Send the approval e-mail again to an approved user
- Report Writer usage per user: reset a counter, or set a user's own limit
- The first wizard's grant (`wizard_access`): its agent has shell tools on the
  demo API server, so grant it only to people you trust
- Logout to end admin session

### Approval e-mail

`lib/mail/approval-email.ts` sends it through CSC's relay
`smtp.pouta.csc.fi:25`, which takes no login and admits Rahti's egress
addresses only, so it cannot be tested from a workstation. It is off while
`MAIL_FROM` is unset, and the Access Requests card says so.

- `MAIL_FROM`: the visible sender, for example `GAIK Toolkit <someone@haaga-helia.fi>`.
- `MAIL_SENDER`: the mailbox the relay checks, which gets the bounces; it
  defaults to `MAIL_FROM`'s address. It must be a real mailbox in a domain whose
  SPF allows CSC: haaga-helia.fi does, gaik.ai does not.
- `MAIL_REPLY_TO`, `SMTP_HOST`, `SMTP_PORT`: optional.

Approving someone already approved sends nothing. A failed send keeps the
approval, the row offers "Send again", and the log has the SMTP code and status
only, never the relay's reply.

### Security

- One shared password, until the demo gets named administrator accounts with the
  organisation's sign-in (planned for after the AI Hackathon, 3 December 2026).
  Until then:
  - The password is compared in constant time.
  - Sign-in attempts are limited: `ADMIN_SIGN_IN_ATTEMPTS` per client address per
    15 minutes (default 5) and `ADMIN_SIGN_IN_ATTEMPTS_TOTAL` for all addresses
    together per hour (default 30), counted in Upstash Redis and, without it, in
    each replica's memory (`lib/admin/sign-in-limit.ts`).
  - Every sign-in and every change an admin makes is logged with a short session
    id (`[admin] set-status user=<id> status=approved session=<id>`), so a change
    can be traced to the sign-in it came from, though not yet to a person.
- Cookie is HTTP-only and secure in production
- The cookie value is **HMAC-signed** (`lib/admin/session.ts`) and carries its own
  expiry, so it cannot be forged client-side. It is signed with
  `ADMIN_SESSION_SECRET` when set, otherwise with a key derived from
  `ADMIN_PASSWORD` with scrypt; the password itself never signs it. Set
  `ADMIN_SESSION_SECRET` in production. Rotating either secret invalidates all
  outstanding admin sessions.
- Every admin server action and admin API route verifies the signature — the
  panel rendering is not the gate.

## Environment Variables

```bash
# Required for auth
ACCOUNTS_DATABASE_URL=postgres://gaik_demo_accounts:<password>@<host>:5432/gaik_demo_accounts
KEYCLOAK_REALM_URL=https://<keycloak>/realms/gaik
KEYCLOAK_CLIENT_SECRET=the-clients-secret
DEMO_PUBLIC_URL=https://<demo>
# Optional, default gaik-demo
# KEYCLOAK_CLIENT_ID=gaik-demo

# Admin dashboard
ADMIN_PASSWORD=your-secure-password
# Signing secret for the admin session cookie. Without it the key is derived
# from ADMIN_PASSWORD.
ADMIN_SESSION_SECRET=a-long-random-string
# Optional: admin sign-in attempts per address per 15 min, and in all per hour
# ADMIN_SIGN_IN_ATTEMPTS=5
# ADMIN_SIGN_IN_ATTEMPTS_TOTAL=30

# Development only (bypasses all auth checks)
BYPASS_AUTH=true
```

## Database

`lib/accounts/schema.sql` has the tables. Only the server reads and writes them, and
every query for a user takes the user's id from the session, never from the request.

The tests of the queries need a Postgres made for them, whose tables they empty;
without one they are skipped. CI runs them.

```bash
docker run --rm -d -p 127.0.0.1:5561:5432 -e POSTGRES_PASSWORD=test postgres:17-alpine
ACCOUNTS_TEST_DATABASE_URL=postgres://postgres:test@127.0.0.1:5561/postgres \
  bun test lib/accounts
```

## Development Tips

- Set `BYPASS_AUTH=true` in `.env.local` to skip auth checks during development
- The admin password should be a strong, unique value in production
- Access request statuses are: `pending`, `approved`, `rejected`
