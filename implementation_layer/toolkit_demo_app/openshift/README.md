# GAIK Demo - OpenShift Deployment

Templates for deploying GAIK Demo to CSC Rahti 2 (OpenShift).

## Architecture

```
┌─────────────────────┐      ┌─────────────────────┐
│   gaik-demo         │      │   gaik-demo-api     │
│   (Frontend)        │─────▶│   (Backend API)     │
│   Port: 3000        │      │   Port: 8000        │
│   PUBLIC ROUTE      │      │   INTERNAL ONLY     │
└─────────────────────┘      └─────────────────────┘
        │
        ▼
  gaik-demo.2.rahtiapp.fi
```

## Staging

A copy of the app for trying changes before production: `https://gaik-demo-staging.2.rahtiapp.fi`.
Push any branch to `deploy/demo-staging` to build and roll it out:

```bash
git push origin <branch>:deploy/demo-staging   # add --force-with-lease after a rebase
```

`staging.yaml` holds the image streams, builds, services and route. The two
`-staging` deployments were created once from the production ones (the live env vars are
not committed) with `BACKEND_URL` pointing at `gaik-demo-api-staging`, the ops and
Langfuse reporting off and a smaller API request. Staging shares Supabase (accounts and
approvals), the database and the model keys with production; sign-in works as in
production and the app's own-key path works without an account. The branch is only a
build trigger, so force-pushing it is fine.

## Deploy on push

Push to the `deploy/demo-app` branch to release both services:

```bash
git push origin main:deploy/demo-app
```

A GitHub webhook starts the two BuildConfigs in `buildconfigs.yaml`, which build the API
and frontend images in Rahti and push them to the `gaik-demo-api` and `gaik-demo`
ImageStreams. The deployments carry image triggers, so they roll out when a build
finishes. Follow a release with `oc get builds -n gaik -w`; roll back with
`oc rollout undo deployment/<name> -n gaik`. The new API pod then runs the smoke test
(`api/smoke.py --on-start`) and reports the result to GAIK ops; a failed or skipped check
shows there as an error of `gaik-demo-api`, and the pod log has the full report.

Every container start runs the smoke test again, so a check whose request crashes the API
turns into a crash loop. The brake is `DEMO_SMOKE_ON_START=0`: `oc set env` rolls out a
pod that skips the smoke test. Remove it once the crash is fixed:

```bash
oc set env deployment/gaik-demo-api DEMO_SMOKE_ON_START=0 -n gaik
oc set env deployment/gaik-demo-api DEMO_SMOKE_ON_START- -n gaik   # after the fix
```

One-time setup, already done for namespace `gaik`: create the `gaik-demo-webhook` secret
(a random `WebHookSecretKey`), `oc apply -f buildconfigs.yaml`, set the triggers with
`oc set triggers deployment/<name> --from-image=<name>:latest -c <name>`, and add each
BuildConfig's GitHub webhook URL (`oc describe bc/<name>`) to the repository.

## Upload malware check

The shared upload check in `api/utils/upload_check.py` runs before processing.

1. **Type:** by default, the file content must match its extension. Routes with their own
   type rules, such as the report writer and source normalizer, can skip this step.
2. **Content:** DOCX, XLSX and XLSM files with macros or ActiveX controls are refused. PDF files
   are refused when they contain JavaScript, launch or import-data actions or rich media, also
   inside compressed object streams (`api/utils/pdf_content.py`). Each PDF is checked in a
   process of its own (`api/utils/pdf_process.py`): at most 20 s and 1 GiB, two at a time.
3. **Malware:** setting `DEMO_MALWARE_SCANNER` enables ClamAV by default.
   `DEMO_MALWARE_SCAN=off` disables the scan. With `DEMO_MALWARE_SCAN=required`, a missing
   scanner address or an unavailable scanner causes the check to refuse the upload.

The check reports 415 for a type mismatch, 422 for rejected content and 503 when a
required scanner cannot give a verdict. The audio and document pipeline streaming
routes send these failures as SSE `error` events. Request body limits apply before the
route runs and can still return an HTTP error.

`GET /health` on the API (`/api/health` through the web app) reports whether scanning
is enabled in `uploads_scanned`. This flag does not test scanner connectivity.

One-time setup in namespace `gaik`. Applying `scanner.yaml` creates only the scanner's own
objects:

```bash
oc apply -f scanner.yaml -n gaik
oc start-build gaik-demo-scanner-git -n gaik --follow
oc rollout status deployment/gaik-demo-scanner -n gaik
oc set env deployment/gaik-demo-api DEMO_MALWARE_SCANNER=gaik-demo-scanner:3310 -n gaik
```

Add the new BuildConfig's GitHub webhook URL (`oc describe bc/gaik-demo-scanner-git`) to the
repository, so a push to `deploy/demo-app` rebuilds the scanner too. The staging API can use
the same scanner. Notes:

- **Signatures:** freshclam updates them from `database.clamav.net` twelve times a day, so
  the pod needs outbound HTTPS. The image also carries the signatures from its build.
- **Memory:** about 1 GiB at rest, up to 3 GiB while an update loads.
- **Turn it off:** `oc set env deployment/gaik-demo-api DEMO_MALWARE_SCANNER-` or
  `DEMO_MALWARE_SCAN=off`.

## Quick Deploy (first install only)

The live deployments carry env vars set with `oc set env` that these manifests lack;
re-applying `deployment-*.yaml` to a running environment drops them.

```bash
# 1. Login to Rahti
oc login --token=<token> --server=https://api.2.rahti.csc.fi:6443

# 2. Switch to project
oc project gaik

# 3. Create secrets (copy and edit first!)
cp secrets.yaml.example secrets.yaml
# Edit secrets.yaml with your values
oc apply -f secrets.yaml

# 4. Deploy
oc apply -f services.yaml
oc apply -f deployment-api.yaml
oc apply -f deployment-frontend.yaml
oc apply -f route.yaml
oc apply -f networkpolicy-api.yaml
```

## Network policy and pod hardening

`networkpolicy-api.yaml` states the intended rule: only the frontend pods reach the API
on port 8000 (`gaik-demo` to `gaik-demo-api`, and `gaik-demo-staging` to
`gaik-demo-api-staging`). `proxy.ts` is the only sign-in, approval and trial gate in
front of the API, so no other pod in the project should reach the API directly. The
kubelet's health probes are not affected, and the API has no route of its own. The
selectors match the live pod labels.

**The policy takes effect only when the shared namespace policy is changed.**
NetworkPolicies add up, and the `gaik` project has `deny-other-namespaces-access`,
which selects every pod (`podSelector: {}`) and admits every pod in the namespace
(`from: [{podSelector: {}}]`), next to `allow-from-router` for the router. While that
policy admits every pod, any pod in the project can still reach the API, with or
without this file. Changing the shared policy is the project owner's decision; until
then this file only states the rule.

When that policy is narrowed, it would keep the other pods and leave the API pods out,
for example:

```yaml
spec:
  podSelector:
    matchExpressions:
      - key: app
        operator: NotIn
        values: [gaik-demo-api, gaik-demo-api-staging]
```

Apply the policy file on its own. Never `oc apply` the deployment manifests to a
running environment: the live deployments carry env vars these files lack.

```bash
oc get networkpolicy -n gaik -o yaml        # what is there now
oc apply -f networkpolicy-api.yaml -n gaik

# Check: each frontend still reaches its API ...
oc exec -n gaik deployment/gaik-demo -- \
  bun -e "fetch('http://gaik-demo-api:8000/health').then(r => console.log(r.status))"
oc exec -n gaik deployment/gaik-demo-staging -- \
  bun -e "fetch('http://gaik-demo-api-staging:8000/health').then(r => console.log(r.status))"
# ... and, once the shared policy no longer admits every pod, another pod does not
# (this times out then):
oc run np-check -n gaik --rm -i --restart=Never --image=curlimages/curl:8.11.1 -- \
  curl -s -m 5 -o /dev/null -w '%{http_code}\n' http://gaik-demo-api:8000/health
```

Roll back with `oc delete networkpolicy gaik-demo-api-from-frontend gaik-demo-api-staging-from-frontend -n gaik`.

The deployment manifests state the container hardening: no privilege escalation, all
Linux capabilities dropped and a non-root user. On Rahti the project's SCC already
applies these to every pod, with Rahti's own seccomp profile, so nothing needs to be
patched on the live deployments, and the manifests name no seccomp profile that could
replace Rahti's. The settings are written down for other clusters. Check what a pod
runs with:

```bash
oc get pods -n gaik -o custom-columns=NAME:.metadata.name,SCC:.metadata.annotations.openshift\.io/scc
```

The root filesystem stays writable: the API writes model caches, uploads and generated
files, and Next.js writes its cache under `/app/.next/cache`.

## Build & Push Images

Use `deploy.sh` — **both** the API and frontend build with a `docker-container`
buildx builder and push single-arch Docker schema2 manifests (Rahti's registry
rejects Docker 29's default OCI/manifest-list output). The API image builds from
the **repository root** so it can bundle the Solution Wizard assets
(`implementation_layer/solution_wizard`); gaik itself comes from the published
PyPI wheel pinned in `api/requirements.txt`:

```bash
cd implementation_layer/toolkit_demo_app/openshift
./deploy.sh api       # build + push + rollout API
./deploy.sh frontend  # build + push + rollout frontend
```

## Restore and Verify Video Search

```bash
cd implementation_layer/toolkit_demo_app/openshift

# Reseed dental demo videos into Allas + pgvector
./deploy.sh seed

# Verify route, env, logs, DB state, Allas prefixes, and media probes
./deploy.sh verify
```

Verification uses `api/scripts/verify_video_search_deployment.py` and fails if:

- live `video-search` has zero indexed videos
- Allas is missing any `dental-demo/<video_id>/video.mp4`, `thumbnail.jpg`, or `subtitles.srt`
- sample playback or thumbnail endpoints fail

## Report runs only from the web app

The report run routes keep their per-user quota in the web app. To make the API
accept those runs only from the web app's route handlers, give both deployments the
same token:

```bash
oc create secret generic gaik-demo-report-run -n gaik \
  --from-literal=REPORT_RUN_TOKEN="$(openssl rand -base64 32)"
oc set env deployment/gaik-demo --from=secret/gaik-demo-report-run -n gaik
oc set env deployment/gaik-demo-api --from=secret/gaik-demo-report-run -n gaik
```

Set it on the frontend first, or both in one go: an API with the token refuses runs
from a frontend without it. Until it is set the API logs a warning once and accepts
runs as before.

## Maintenance break

The frontend can close the demo for a break and show a maintenance page
(`lib/maintenance.ts`). It is switched with `oc set env` on the **frontend**
deployment only (`gaik-demo`, or `gaik-demo-staging`). Never `oc apply` the
manifests for it: the live deployment carries env vars they lack. Each
`oc set env` rolls out a new frontend pod.

| Variable | Value |
| -------- | ----- |
| `DEMO_MAINTENANCE` | `planned`: nothing is refused, every page shows a banner about the coming break. `on`: every page answers with the maintenance page (Finnish first, English below) and every API call, the report runs included, with `503`, `Retry-After` and `x-demo-maintenance: on`; an open page reloads into the maintenance page on its next call. Unset or anything else: off |
| `DEMO_MAINTENANCE_START` | Optional, ISO 8601 with `Z` or an offset (`2026-12-04T16:00:00Z`, `2026-12-04T18:00+02:00`): when a planned break begins, for the banner. A time without an offset is ignored, since the pod runs in UTC |
| `DEMO_MAINTENANCE_UNTIL` | Optional, ISO 8601 with `Z` or an offset: when the break is expected to end, for the page, the banner and `Retry-After` (5 minutes without it) |
| `DEMO_MAINTENANCE_MESSAGE` | Optional: one line of your own on the page and the banner, plain text, at most 500 characters |

While the mode is on, an admin session (`/admin`) still gets in, to check the
demo before it opens; `/admin`, its API and `/privacy` stay open for that. The
frontend answers `/api/health` itself (`{"status": "maintenance"}`), so its
probes pass while the API is down for the break and the maintenance page stays
up. A run already streaming through the frontend ends when the frontend pod is
replaced, so switch the mode on before the work starts, not during a run.

```bash
# Some hours before: the banner.
oc set env deployment/gaik-demo -n gaik DEMO_MAINTENANCE=planned \
  DEMO_MAINTENANCE_START=2026-12-04T16:00:00Z DEMO_MAINTENANCE_UNTIL=2026-12-04T18:00:00Z
# At the start: close. Sign in at /admin to check the demo during the break.
oc set env deployment/gaik-demo -n gaik DEMO_MAINTENANCE=on
# Open again.
oc set env deployment/gaik-demo -n gaik DEMO_MAINTENANCE- \
  DEMO_MAINTENANCE_START- DEMO_MAINTENANCE_UNTIL- DEMO_MAINTENANCE_MESSAGE-
```

What the mode cannot cover: while the frontend pod itself is down or being
replaced, nothing answers, and the Rahti router shows its own error page.

## Environment Variables

### Frontend (gaik-demo)

| Variable                               | Description          | Source                                 |
| -------------------------------------- | -------------------- | -------------------------------------- |
| `BACKEND_URL`                          | Internal API URL     | Hardcoded: `http://gaik-demo-api:8000` |
| `ADMIN_PASSWORD`                       | Admin dashboard auth | Secret: `gaik-demo-admin`              |
| `ADMIN_SESSION_SECRET`                 | Signs the admin session cookie; without it the key is derived from `ADMIN_PASSWORD` | Secret: `gaik-demo-admin` |
| `ADMIN_SIGN_IN_ATTEMPTS`, `ADMIN_SIGN_IN_ATTEMPTS_TOTAL` | Optional. Admin sign-in attempts per address per 15 minutes (5) and in all per hour (30) | `oc set env` |
| `REPORT_RUN_TOKEN`                     | Optional. Sent by the report route handlers; the API refuses report runs without it once it is set there too | Secret: `gaik-demo-report-run` |
| `NEXT_PUBLIC_SUPABASE_URL`             | Supabase project URL | Secret: `gaik-demo-supabase`           |
| `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` | Supabase anon key    | Secret: `gaik-demo-supabase`           |
| `SUPABASE_SECRET_KEY`                  | Supabase service key | Secret: `gaik-demo-supabase`           |
| `KEYCLOAK_REALM_URL`, `KEYCLOAK_CLIENT_ID`, `DEMO_PUBLIC_URL` | Optional, off unless `KEYCLOAK_REALM_URL` is set. Sign-in with the GAIK account: the realm's address, the client (default `gaik-demo`) and the demo's own address, which is needed with it. Set up Supabase and Keycloak first, see "Sign-in with the GAIK account" in `docs/AUTH_FLOW.md` | `oc set env` |
| `MAIL_FROM`, `MAIL_SENDER`, `MAIL_REPLY_TO` | Optional, off unless `MAIL_FROM` is set. The approval e-mail's sender, the mailbox the relay checks (defaults to `MAIL_FROM`'s address; a real mailbox in a domain whose SPF allows CSC, such as haaga-helia.fi) and the reply address | `oc set env` |
| `SMTP_HOST`, `SMTP_PORT`               | Optional. The approval e-mail's relay, default `smtp.pouta.csc.fi:25` (no login; Rahti's egress addresses only) | `oc set env` |
| `WIZARD_MESSAGES_PER_DAY` | Optional. Messages one user may send to the first wizard in a day, UTC (40); needs Upstash Redis | `oc set env` |
| `TRIAL_RUNS_PER_DAY`, `TRIAL_RUNS_PER_DAY_TOTAL`, `TRIAL_REPORTS`, `TRIAL_HOURS` | Optional. A pending user's runs per day (30), all pending users' runs per day together (300), reports (1) and the hours after sign-up the trial lasts (72; 0 = until approval); needs Upstash Redis | `oc set env` |
| `REPORT_WRITER_MAX_REPORTS`            | Reports per approved user (default 5; `1000000` is no limit, as on the live demo since 26.11.2026) | `oc set env` |
| `DEMO_MAINTENANCE`, `DEMO_MAINTENANCE_START`, `DEMO_MAINTENANCE_UNTIL`, `DEMO_MAINTENANCE_MESSAGE` | Optional, off unless set. Maintenance mode, see "Maintenance break" | `oc set env` |
| `WIZARD_V2_URL`                        | Optional. Wizard V2 address the `/solution-wizard` notice links to, read at run time | `oc set env` |

`WIZARD_ACCESS_SECRET` is no longer read: `/api/wizard` is gated by the per-user
wizard grant from `/admin`, not by a shared key. Remove it from both frontend deployments first, then from the secret if it is there
(the patch fails harmlessly when the key is absent):

```bash
for d in gaik-demo gaik-demo-staging; do
  oc set env deployment/$d WIZARD_ACCESS_SECRET- -n gaik
done
oc get secret/gaik-demo-admin -n gaik -o jsonpath='{.data}' | grep -q WIZARD_ACCESS_SECRET &&
  oc patch secret/gaik-demo-admin -n gaik --type=json \
    -p '[{"op":"remove","path":"/data/WIZARD_ACCESS_SECRET"}]'
```

### Backend (gaik-demo-api)

| Variable                    | Description              | Source                       |
| --------------------------- | ------------------------ | ---------------------------- |
| `AZURE_API_KEY`             | Azure OpenAI API key     | Secret: `gaik-demo-api-keys` |
| `AZURE_ENDPOINT`            | Azure OpenAI endpoint    | Secret: `gaik-demo-api-keys` |
| `AZURE_API_VERSION`         | Azure API version        | Secret: `gaik-demo-api-keys` |
| `DOCLING_API_BASE`          | Docling parser API URL   | Secret: `gaik-demo-api-keys` |
| `DOCLING_API_PASSWORD`      | Docling parser API key   | Secret: `gaik-demo-api-keys` |
| `REPORT_RUN_TOKEN`          | Optional. The same value as on the frontend: report runs (Report Writer, v2, Source Normalizer, Knowledge Curator, Knowledge Synthesis) are accepted only with it | Secret: `gaik-demo-report-run` |
| `ANTHROPIC_FOUNDRY_API_KEY` | Claude server models and the Vision Extractor's Claude path: Azure Foundry API key | Secret: `gaik-demo-api-keys` |
| `ANTHROPIC_FOUNDRY_RESOURCE`| Claude server models and the Vision Extractor's Claude path: Azure Foundry resource name | Secret: `gaik-demo-api-keys` |
| `CLAUDE_CODE_USE_FOUNDRY`   | The first Solution Wizard in the browser: `1` sends its agent to Azure Foundry. With the two Foundry variables above it turns the wizard on | Secret: `gaik-demo-api-keys` |
| `ANTHROPIC_DEFAULT_SONNET_MODEL` | The first wizard's model id (`ANTHROPIC_MODEL` wins when set) | Secret: `gaik-demo-api-keys` |
| `WIZARD_MAX_SESSIONS`, `WIZARD_MAX_MESSAGES` | Optional. First-wizard sessions at once (3) and messages per session (60) | `oc set env` |
| `WIZARD_AGENT_MAX_BUDGET_USD` | Optional, off unless set. The CLI's estimated USD one first-wizard session's agent may spend | `oc set env` |
| `WEB_SCRAPER_ALLOWED_DOMAINS` | Optional, off unless set. The domains the Web Scraper demo may read, comma-separated (`gaik.ai,haaga-helia.fi` were the default until it became off by default). Without it the page says scraping is off and a run gets 503 | `oc set env` |
| `GOOGLE_CLOUD_LOCATION` | Optional. The Vertex AI location of the server's model calls made through gaik's providers (default `eu`); those requests stay there. The Vision Extractor's own Gemini calls use `GOOGLE_GENERATE_CONTENT_URL` instead | `oc set env` |
| `GOOGLE_CLOUD_LOCATION_FALLBACK` | Optional, off unless set. A location (for example `global`) that takes over when the Vertex location does not serve a model or does not answer | `oc set env` |
| `GOOGLE_VERTEXAI_LOCATION` | Set it to `eu`. The location of the LLM judge's own Gemini calls, which do not read `GOOGLE_CLOUD_LOCATION`; unset, gaik asks the EU first and falls back to the global endpoint | `oc set env` |
| `DEMO_SMOKE_ON_START`, `DEMO_SMOKE_EXCEPT` | Optional. `0` (or `false`, `no`, `off`) stops the smoke test after each start, the brake in a crash loop (see "Deploy on push"); the checks a deployment leaves out of it, comma-separated | `oc set env` |

## Route Annotations

The public route (`gaik-demo.2.rahtiapp.fi`) has these HAProxy annotations:

| Annotation | Value | Purpose |
|---|---|---|
| `haproxy.router.openshift.io/timeout` | `15m` | Allow long-running RAG indexing |
| `haproxy.router.openshift.io/proxy-body-size` | `128m` | Upload envelope hint; actual limits are enforced by the application |
| `haproxy.router.openshift.io/response-buffering` | `off` | Enable SSE streaming passthrough |
| `haproxy.router.openshift.io/disable-cookies` | `true` | Not needed for this app |

These are defined in `route.yaml` and applied via `oc apply -f route.yaml`.

## Deploy Script

```bash
cd implementation_layer/toolkit_demo_app/openshift

# Deploy API only
./deploy.sh api

# Deploy frontend only
./deploy.sh frontend

# Deploy both (skips DB if POSTGRESQL_PASSWORD not set)
./deploy.sh all

# Seed dental demo videos
./deploy.sh seed

# Verify deployment
./deploy.sh verify
```

## Files

| File                       | Description                      |
| -------------------------- | -------------------------------- |
| `deployment-frontend.yaml` | Frontend deployment (Next.js)    |
| `deployment-api.yaml`      | Backend API deployment (FastAPI) |
| `services.yaml`            | ClusterIP services for both      |
| `route.yaml`               | Public HTTPS route for frontend  |
| `networkpolicy-api.yaml`   | Only the frontend reaches the API (apply on its own) |
| `secrets.yaml.example`     | Example secrets template         |

## Report Writer upload limits

Both Report Writer versions allow **100 MiB per run** by default, set by
`REPORT_WRITER_MAX_UPLOAD_MB`. The **frontend** route handlers read it at runtime for
both versions: V1 counts the uploaded files and the sample report, V2 also counts the
workspace artifacts sent with each stage, so a V2 run with 100 MiB of files alone is
already over. The Source Normalizer, Knowledge Curator and Knowledge Synthesis run
routes use the same value. The Python API reads it again for V1 only
(`api/utils/report_runs.py`, checked in `api/routers/report_writer.py`). The manifests
set it on the frontend only; to change the limit, set it on both deployments without
applying their manifests:

```bash
oc set env deployment/gaik-demo REPORT_WRITER_MAX_UPLOAD_MB=100 -n gaik
oc set env deployment/gaik-demo-api REPORT_WRITER_MAX_UPLOAD_MB=100 -n gaik
```

The variable changes the server-side limit at runtime, within two caps built into the
images. The V1 page itself refuses more than `REPORT_UPLOAD_MAX_MB` (100) of input
files and sample report before sending (`lib/report-writer/upload-limit.ts`), so V1
stays at 100 MiB whatever the variable says; additional context attached as a file
counts only on the server. Every one of these run routes reads at most 128 MiB of a
request (`max_mb` in `api/upload_limits.json`, built into both images), and the
frontend image sets `experimental.proxyClientMaxBodySize` to **128 MiB** so multipart
boundaries, filenames and configuration fit above the file budget. Going past either
cap means changing those values and rebuilding the images. The Route retains
a matching body-size annotation as a hint; do not rely on it as enforcement.
The Report Writer handler enforces the file budget; unrelated demos retain their
own limits. The Route timeout remains 15 minutes.

Verify authenticated V1 uploads through the public Route at exactly 100 MiB of
files and just over it: the former must parse successfully, the latter must return
the application's HTTP 413. For V2, size one stage request so that its files and
workspace together are at the limit, then just over it. Also complete a real audio report and check streaming,
downloads, frontend memory and pod restarts.
