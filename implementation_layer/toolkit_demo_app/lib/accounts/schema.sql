-- The demo's own accounts, sign-in sessions and feedback. Run by
-- scripts/accounts-db.ts, as the database's owner; safe to run again.
--
-- Passwords are in Keycloak. An account is tied to its Keycloak user by
-- keycloak_sub at the first sign-in; one brought from an earlier sign-in
-- service has none until then and is found by its address (lib/accounts/store.ts).

create table if not exists accounts (
  user_id uuid primary key default gen_random_uuid(),
  keycloak_sub text unique,
  email text not null,
  full_name text not null,
  company text,
  use_case text,
  status text not null default 'pending'
    check (status in ('pending', 'approved', 'rejected')),
  reviewed_at timestamptz,
  created_at timestamptz not null default now(),
  wizard_access boolean not null default false,
  reports_count integer not null default 0,
  report_tokens_used bigint not null default 0,
  last_report_at timestamptz,
  report_limit_override integer
);

-- Two accounts waiting for the same address could not be told apart.
create unique index if not exists accounts_waiting_email
  on accounts (lower(email)) where keycloak_sub is null;

-- Only a hash of the browser's token: reading this table opens no session.
create table if not exists sessions (
  token_hash text primary key,
  user_id uuid not null references accounts on delete cascade,
  started_at timestamptz not null default now(),
  seen_at timestamptz not null default now()
);
create index if not exists sessions_user on sessions (user_id);

create table if not exists feedback (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references accounts on delete cascade,
  demo_type text not null,
  rating smallint not null check (rating between 1 and 5),
  comment text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (user_id, demo_type)
);
