# toolkit_demo_app agent instructions

The repository's `AGENTS.md` applies here too; it has the commands that check the demo.
Paths below are relative to this folder.

## conventions

- Backend API: Use gaik toolkit (https://pypi.org/project/gaik/) - see the [docs site](https://gaik-project.github.io/gaik-toolkit/) for full documentation
- Package managers: Use bun and uv, not npm
- API proxy: `proxy.ts` – Next.js 16 proxy for API requests (replaced middleware.ts)
- Tailwind v4: Use `globals.css` theme variables
- UI components: Prefer shadcn/ui components
- Never commit real customer data (orders, BOMs, pricing, PII) — use synthetic samples only

## access, ownership and deployment on Rahti

- Deploy by pushing to the `deploy/demo-app` branch: `git push origin main:deploy/demo-app`.
  A GitHub webhook starts the BuildConfigs in `openshift/buildconfigs.yaml`, and the
  deployments roll out when the images land. `openshift/deploy.sh` is the local fallback.
- Every rollout runs the live smoke test (`api/smoke.py`) in the new API pod by itself:
  the image starts it in the background once the server answers (`--on-start`), and it
  sends the result to GAIK ops, an `error` event for `gaik-demo-api` when a check failed
  or was skipped. Chosen because it needs no new secret: a GitHub check would need a
  Rahti service-account token in the repository to `oc exec`, or a service token that
  takes it past `proxy.ts`. It runs only with `OPS_URL` and `OPS_INGEST_KEY` set;
  `DEMO_SMOKE_ON_START=0` turns it off, `DEMO_SMOKE_EXCEPT` leaves out checks a
  deployment lacks on purpose, and a pod restart runs it again (about 0.02 USD on
  gpt-6-luna). By hand: `oc exec -n <namespace> deployment/gaik-demo-api -- python smoke.py`,
  `--strict` to fail on a skip; it exits 1 when a use case fails with the installed gaik
  and the configured model. A router without a check is listed in `smoke.py` with the reason.
- Keep `main` and `deploy/demo-app` level: land anything that reached the deploy branch in
  `main` by PR, so the push stays a fast-forward. Never force-push it; if it is ahead, merge it first.
- Never `oc apply` the deployment manifests in `openshift/`: the live deployments carry
  env vars (Allas, `DATABASE_URL`, TTS, report-writer limits) set with `oc set env` that
  the manifests lack, and applying them drops those.
- The API image installs gaik from PyPI, not from this repository, so a gaik fix reaches
  the demo app only after a release and a bump of the gaik pin in `api/requirements.txt`;
  then rewrite `api/requirements.lock` with the demo's `scripts/lock_api_requirements.sh`
  and commit both files.
  The demo's local uv environment uses this repository's gaik as an editable install
  (`[tool.uv.sources]` in its `pyproject.toml`), so a local run can pass on a fix that
  the deployed demo lacks.
- `proxy.ts` gates every request to the FastAPI backend. The Next.js routes in its
  `isNextApiRoute` list skip that gate and check the caller themselves: sign-in and
  `/admin`; the report runs (`app/api/*/run/route.ts`), which forward after
  `lib/report-writer/gate.ts` (sign-in, approval or trial, report quota); and the
  helpdesk chat and AI Act screening, which run their model in Next.js with the same
  rate limit, approval and trial checks. A path added to that list gets no gate unless
  its route adds one. Every state-changing method needs a signed-in, approved user
  (`lib/api-access.ts`), or a pending one within the daily trial allowance
  (`lib/trial.ts`, counted in Upstash Redis, off without it). The first Solution
  Wizard's API, `/api/wizard`, also needs the per-user `wizard_access` grant from
  `/admin`, for reads too: its agent has shell tools in the API pod. A write to data
  that every visitor shares needs a signed-in user with the `/admin` session
  (`writesSharedData`), and the API serves no route that writes the shared
  video-search index. A video's playback and thumbnail links go to signed-in users
  only (`handsOutStorageLink`, checked again in `api/routers/video_search.py`).
  A generated result (PDF, subtitles, tabular session) belongs to the user whose run
  made it: the proxy sends the signed-in user in `X-GAIK-User`, and the API refuses a
  state-changing request from outside its pod that names none (`api/utils/caller.py`;
  the route handlers that call the API themselves send it too). The API serves the
  result by id only to that user (`api/utils/result_owner.py`). A RAG collection belongs
  to the user who indexed it the same way; the shared example collections serve everyone.
  Each run, and each result download, leaves one `gaik.audit` log line with the user id,
  the route template and the status, never content or file names (`api/utils/audit.py`).
  The Postgres agent's model-written SQL runs on its own read-only role
  (`POSTGRES_AGENT_DATABASE_URL`, created with `api/scripts/postgres_agent_role.sql`);
  the API refuses a role that can write, create, replicate, call a SECURITY DEFINER
  function or one that reads server files, is a member of another role or can read
  outside the demo schema, and falls back to
  `DATABASE_URL` with a warning while the variable is unset.
