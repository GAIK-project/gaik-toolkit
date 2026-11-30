# The stack on Rahti

The collection and observability stack in its own Rahti project, `gaik-aiops`, apart from the `gaik`
project that runs the wizard and the demo apps. Both projects belong to the same CSC project and share
its quota.

| File | What |
|---|---|
| `kustomization.yaml` | The base, plus Rahti's images, Routes and sign-in |
| `buildconfigs.yaml` | Builds the MLflow and sink images on Rahti from this repository |
| `mlflow-signin.yaml` | Sign-in in front of MLflow (oauth2-proxy, the GAIK Keycloak); MLflow has none of its own |
| `mlflow-auth.yaml`, `mlflow-auth-nginx.conf` | Between the sign-in and MLflow: keeps deleting closed |
| `patch-grafana-oidc.yaml` | Grafana signs in at the GAIK Keycloak; its groups give the organisations and roles |
| `routes.yaml` | `https://grafana-gaik-aiops.2.rahtiapp.fi` and `https://mlflow-gaik-aiops.2.rahtiapp.fi`, the only place the host names are written |
| `patch-rahti-seccomp.yaml` | Drops the base's `RuntimeDefault` seccomp request; Rahti's SCC gives every pod its own profile anyway |
| `patch-rahti-cpu-requests.yaml` | Raises CPU requests to Rahti's limit range: at least 50m, limit at most five times the request |
| `patch-grafana-public-url.yaml`, `patch-mlflow-public-host.yaml` | Tell Grafana and MLflow their public addresses, copied from the Routes' `spec.host` |
| `patch-image-triggers.yaml` | Pins the MLflow and sink Deployments to the digest of the last build and rolls them out after a build |
| `networkpolicy-router.yaml` | Lets the OpenShift router reach Grafana and the MLflow sign-in, nothing else |
| `create-secrets.sh` | Generates the Secrets on Rahti, once; nothing goes to git |
| `send-test-event.sh` | Sends one test event and prints its trace id |
| `otlp-ingress.yaml`, `otlp-ingress-collector.yaml`, `patch-otlp-ingress.yaml` | The token-checked OTLP way in for producers in other projects (M2) |
| `otlp-wizard-api.yaml` | The wizard API's own token-checked way in: the only one message text passes from |
| `remove_session_traces.py` | Finds one wizard session's traces in MLflow and deletes them, for a user's removal request |

## Deploy

Log in first: in the Rahti console, your name, *Copy login command*, *Display Token*, and run the
`oc login` line in a terminal. Run everything from `gaik-aiops/`.

```bash
oc new-project gaik-aiops --display-name="GAIK AIOps" --description="csc_project: <CSC project number>"   # once
oc project gaik-aiops
deploy/k8s/stack/overlays/rahti/create-secrets.sh                                                          # once
oc kustomize --load-restrictor LoadRestrictionsNone deploy/k8s/stack/overlays/rahti | oc apply -f -
oc start-build aiops-mlflow --follow
oc start-build aiops-sink --follow
oc get pods -w        # until every pod is Running and ready
```

`oc apply -k` cannot be used: it has no load restrictor option, and the configuration lives in
`deploy/compose`. Apply the rendered output as above. To preview a change, add `--dry-run=server` to
`oc apply`.

A finished build is a rollout: OpenShift writes the new image's digest into every Deployment that uses
it (`patch-image-triggers.yaml`; MLflow's image also serves `otel-collector`'s init container and
`grafana-setup`) and rolls them out. Between builds, every pod runs the digest it was rolled out with,
also after a reschedule. Start a build only when you mean to roll out what `develop` holds now: the
builds take the `develop` branch (`spec.source.git.ref`). After `oc apply`, the Deployments briefly show
`:latest` until the trigger writes the digest back. To build your last local commit instead, upload the repository:
`oc start-build aiops-mlflow --from-repo=.. --follow` (from `gaik-aiops/`; the BuildConfig's
`contextDir` then finds the Dockerfile inside it).

## Signing in

People sign in with their GAIK account at the Keycloak in the `gaik` project
(`implementation_layer/deploy/keycloak/README.md`); Grafana's sign-in page shows only
*Sign in with GAIK*, not its own username and password form. Two groups there decide what they get:

| Keycloak group | Grafana | MLflow |
|---|---|---|
| `aiops-admin` | Main Org.: Admin, *Security*: Viewer (audit trail) | read and change, not delete |
| `aiops-viewer` | Main Org.: Viewer | read and change, not delete |
| neither | sign-in refused | 403 |

An approver adds people to the groups in the realm console (`/admin/gaik/console/`) or with
`deploy.sh add-users` (`someone@example.org,aiops-viewer`). Only `aiops-admin` joins the *Security*
organisation, because any member can run their own queries on the audit store through its datasource.

Register the two clients once, from the repository root, logged in to both projects:

```bash
SECRET_NAMESPACE=gaik-aiops PROJECT=gaik implementation_layer/deploy/keycloak/deploy.sh \
  add-client aiops-grafana https://grafana-gaik-aiops.2.rahtiapp.fi /login/generic_oauth
SECRET_NAMESPACE=gaik-aiops PROJECT=gaik implementation_layer/deploy/keycloak/deploy.sh \
  add-client aiops-mlflow https://mlflow-gaik-aiops.2.rahtiapp.fi
```

They make the Secrets `aiops-grafana-signin` and `aiops-mlflow-signin` here; apply the overlay after.
On a new stack, restart Grafana once after `grafana-setup` has created the *Security* organisation
(`oc rollout restart deployment/grafana`): Grafana looks the organisation up by name when it starts,
and until then `aiops-admin` gets no *Security* membership.

- **No local Grafana users for people.** Grafana does not link a local user to a GAIK sign-in with the
  same address (insecure email lookup is off); that person's sign-in would fail. Add people in Keycloak.
- **Grafana's local admin** (`admin`, `oc extract secret/aiops-grafana --keys=admin-password --to=-`)
  stays for `grafana-setup`'s API calls with basic auth. The sign-in page shows only *Sign in with
  GAIK*, so the local admin cannot sign in there: when Keycloak is down, use the API with basic auth,
  or switch the form back on with
  `oc set env deploy/grafana -c grafana GF_AUTH_DISABLE_LOGIN_FORM=false` and set it back to `true`
  when done.
- **MLflow** cannot delete through the Route: `mlflow-auth` answers 403 to the `DELETE` method and to
  MLflow's `…/delete` and `…/delete-<what>` endpoints. MLflow's own pages need other write requests, so
  it cannot be made read-only. Delete as a project member instead, through
  `oc port-forward svc/mlflow 5000:5000`.
- The Secret `aiops-mlflow-auth` of the earlier shared sign-in is no longer used; delete it after the
  switch (`oc delete secret aiops-mlflow-auth`).

## Test event

```bash
oc port-forward svc/otel-collector 4318:4318          # second terminal; needs access to the project
deploy/k8s/stack/overlays/rahti/send-test-event.sh
```

The script prints a trace id. It sends a trace (a run span and one LLM-call span) and an audit log
record on the same trace, all with a user id, a client IP and prompt and response text.

- **MLflow:** *Experiments*, *Default*, *Traces*: the trace with that id. On the spans,
  `enduser.pseudo.id` is a 64-character hash and `enduser.id` is gone, `client.address` is
  `192.0.2.0`, and the LLM-call span has no `gen_ai.input.messages` or `gen_ai.output.messages` and no
  `mlflow.spanInputs` or `mlflow.spanOutputs` (the collector passes those two from the wizard API's
  chat spans only, and only by its own way in, below), so the trace's Request and Response are empty.
- **Grafana** (as admin): switch to the *Security* organisation, *Audit trail* dashboard, *Latest events*: the
  row with the same `trace_id`, its actor a hash and its client address `192.0.2.0`.

## The wizard's way in (M2)

The wizard runs in `gaik`, so its events cross projects. The base's `allow-otlp-from-producers` policy
(namespace label `gaik-aiops/producer=true`) needs a label on `gaik` that this project cannot set, so
the way in is a Route:

- `otlp-ingress.yaml`: the Route `otlp` (`https://otlp-gaik-aiops.2.rahtiapp.fi`, edge TLS) to the
  collector's port 4320, and a router NetworkPolicy for that port only. Ports 4317 and 4318 stay
  inside the project.
- `otlp-ingress-collector.yaml`: a second OTLP/HTTP receiver on 4320 behind the collector's
  `bearertokenauth` extension, read as a third `--config` file. Each pipeline's receiver list is given
  in full there (lists are replaced, not merged), so data from both receivers goes through the same
  privacy processors. A request without the token gets 401.
- The token is in the Secret `aiops-otlp-ingress` (`create-secrets.sh`).

A producer gets the same token in a Secret of its own project, as `OTEL_EXPORTER_OTLP_HEADERS`
(`Authorization=Bearer%20<token>`), copied without printing it:

```bash
printf 'apiVersion: v1\nkind: Secret\nmetadata:\n  name: <producer>-otlp\ntype: Opaque\nstringData:\n  OTEL_EXPORTER_OTLP_HEADERS: "Authorization=Bearer%%20%s"\n' \
  "$(oc extract secret/aiops-otlp-ingress -n gaik-aiops --keys=token --to=-)" | oc create -n <project> -f -
oc set env deployment/<producer> -n <project> -c <container> --from=secret/<producer>-otlp \
  OTEL_EXPORTER_OTLP_ENDPOINT=https://otlp-gaik-aiops.2.rahtiapp.fi
```

Set it on the wizard's api container only, not on its agent container. The wizard's dashboards read
`service_name="wizard-v2-api"`, the API's default `OTEL_SERVICE_NAME`, so leave that unset. Name the
instance's environment in the same `oc set env`, for example for s4:

```bash
oc set env deployment/wizard-v2-s4-api -n gaik -c wizard-v2-s4-api \
  OTEL_RESOURCE_ATTRIBUTES=deployment.environment.name=s4
```

The dashboards' Environment picker and the per-environment alerts read it, and MLflow keeps it as a
tag of each of the instance's traces: every environment shares the `wizard-v2-api` experiment, and
``tags.`deployment.environment.name` = 's4'`` in its trace search shows one. Without it the instance
sends unlabelled: its numbers mix with the others' under "All", its traces carry no tag, and on this stack
`WizardRequiredEnvironmentDown` fires for s4 once s4 has sent nothing labelled for a day
(`deploy/compose/prometheus/rahti/wizard-required-environments.yml`). The deployment manifests do not
set any of these variables, so set them again on a re-created deployment or a new instance; `oc apply`
of the manifests keeps them. To test the
way in: `OTLP_ENDPOINT=https://otlp-gaik-aiops.2.rahtiapp.fi OTLP_TOKEN=... send-test-event.sh`.

The text of chat messages and replies is sent only where the instance is switched to it, one
instance at a time, and then only for sessions whose user allowed storing under the question that names
the text (the wizard API's README, "Message and reply text on a turn's spans"):

```bash
oc set env deployment/wizard-v2-s4-api -n gaik -c wizard-v2-s4-api WIZARD_AIOPS_RECORD_TEXT=1
```

Switching it on records text from the next turn on, also for a session already in progress whose
user answered the question that names the text while the switch was off.
`WIZARD_AIOPS_RECORD_TEXT-` in the same command switches it off again; later turns carry no text, and
what MLflow already stored stays. The instance must send by the wizard API's own way in (next
section), or the collector drops the text on the way.

## The wizard API's own way in

The collector lets the text of chat messages and replies through from the wizard API alone. The
service name in the data is the sender's own word and every producer of the shared way in holds the
same token, so the collector goes by neither: the wizard API has a way in of its own.

- `otlp-wizard-api.yaml`: the Route `otlp-wizard-api`
  (`https://otlp-wizard-api-gaik-aiops.2.rahtiapp.fi`, edge TLS) to the collector's port 4321, and a
  router NetworkPolicy for that port.
- The receiver is in the shared configuration (`deploy/compose/otel-collector.yaml`,
  `otlp/wizard-api`), so the compose stack has it too. It takes a request only with its own token.
  Traces from it go through a pipeline of their own, which keeps span inputs and outputs on the two
  chat spans of the service `wizard-v2-api`; the pipeline of every other way in drops them from
  every span. Nothing in the data decides which pipeline a trace takes.
- The token is in the Secret `aiops-otlp-wizard-api` (`create-secrets.sh`). s4 and staging share it.

Only the wizard's api container gets this token: not its agent container, the web app, a sandbox
run or any other producer. Whoever holds it is the wizard API to the collector. Everything else the
wizard API sends (numbers, traces without text, logs) arrives by either way in; other producers
stay on the shared one and change nothing.

### Switching over

Nothing stops while this is done. The shared way in stays open, and an instance keeps sending there
until its own step; what it sends there in the meantime arrives as before, without message text.
Run from `gaik-aiops/`, logged in to both projects.

1. **The token**, before the collector is rolled out: its new pod does not start without the Secret
   (the old pod keeps running meanwhile). The script adds what is missing and keeps every Secret
   that exists:

   ```bash
   oc project gaik-aiops
   deploy/k8s/stack/overlays/rahti/create-secrets.sh        # "created aiops-otlp-wizard-api", the rest "kept"
   ```

2. **The collector**: apply the overlay and wait for the new pod.

   ```bash
   oc kustomize --load-restrictor LoadRestrictionsNone deploy/k8s/stack/overlays/rahti | oc apply -f -
   oc rollout status deployment/otel-collector
   ```

3. **Check both ways in.** The shared one still takes a test event (`send-test-event.sh` with
   `OTLP_ENDPOINT=https://otlp-gaik-aiops.2.rahtiapp.fi` and `OTLP_TOKEN`, as before), and the new
   one answers 401 to a request without a token:

   ```bash
   curl -s -o /dev/null -w '%{http_code}\n' -X POST -H 'Content-Type: application/json' -d '{}' \
     https://otlp-wizard-api-gaik-aiops.2.rahtiapp.fi/v1/traces
   ```

   The wizard's dashboards keep showing every instance: none has been touched yet.

4. **s4**: copy the token into the wizard's project as a Secret of its own, without printing it, and
   point the api container at the new address and the new Secret (one rollout). The lines are
   chained: when one fails, nothing after it runs, so the instance is never pointed at the new
   address with another token or with none. The token is read into a shell variable first, since a
   read that fails inside the `printf` line would go unseen and leave an empty token; the variable
   is checked, never printed, and dropped at the end. The Secret's name is new on purpose; if
   `oc create` says it already exists, stop and look at what holds that name before going on.

   ```bash
   token="$(oc extract secret/aiops-otlp-wizard-api -n gaik-aiops --keys=token --to=-)" && [ -n "$token" ] \
     && printf 'apiVersion: v1\nkind: Secret\nmetadata:\n  name: wizard-api-own-way-in\ntype: Opaque\nstringData:\n  OTEL_EXPORTER_OTLP_HEADERS: "Authorization=Bearer%%20%s"\n' \
          "$token" | oc create -n gaik -f - \
     && oc set env deployment/wizard-v2-s4-api -n gaik -c wizard-v2-s4-api --from=secret/wizard-api-own-way-in \
          OTEL_EXPORTER_OTLP_ENDPOINT=https://otlp-wizard-api-gaik-aiops.2.rahtiapp.fi \
     && oc rollout status deployment/wizard-v2-s4-api -n gaik
   unset token
   ```

   Then use s4 once and check that it still arrives: the *Wizard operations* dashboard with
   Environment `s4` shows the requests, and MLflow's `wizard-v2-api` experiment has the new trace
   (``tags.`deployment.environment.name` = 's4'``).

5. **staging**, after announcing it: the `oc set env` and `oc rollout status` lines on its api
   deployment, with the Secret step 4 made (make it the same way first if that instance runs in
   another project), and the same check.

6. **Message text**, only now and one instance at a time: `WIZARD_AIOPS_RECORD_TEXT=1` as above. A
   chat turn of a session whose user allowed storing the text then shows its Request and Response in
   MLflow.

To go back at any step, point the instance at the shared way in again: the same `oc set env` with
its earlier Secret and `OTEL_EXPORTER_OTLP_ENDPOINT=https://otlp-gaik-aiops.2.rahtiapp.fi`. Its
numbers and traces arrive as before; its message text is dropped again.

A new instance of the wizard API starts at step 4. To change the token, replace
`aiops-otlp-wizard-api` and restart the collector (`oc rollout restart deployment/otel-collector`),
then give the Secret in the wizard's project the new value and restart every api deployment that
reads it (`oc rollout restart deployment/<api> -n gaik`): a pod reads its Secret only when it
starts. In between, the instances are refused (401) and their monitoring pauses, so do it in one go.

## Removing one session's traces

A user can ask for what was stored of a session for monitoring to be removed; the wizard's privacy
notice sends them to its contact for that. A trace in MLflow names no account and no session id. It
carries the session's pseudonym, the keyed hash the collector makes of the session id, so removal
goes by session id, one session at a time.

### What is needed from the user

- **The session's id.** It is the last part of the session's address (`/sessions/<id>`), and
  `session_id` in the `session.json` of the session's download.
- **Or the account's e-mail address and the environment** (s4, staging), while the session still
  exists: `python -m wizard_api.session_admin list <e-mail>` in that instance's api pod lists the
  account's sessions with their ids (the wizard API's README, "Deleting a session").
- The time of the conversation is not needed to find the traces. It is a check that those found are
  the ones meant: the tool prints each trace's time.

If the user also wants the session itself deleted, note its id first and delete it after: once it is
gone, the account no longer leads to the id.

### When the session is already gone

A session is removed by its user, by an operator, or by the nightly clean-up when nobody has
changed it for 90 days. What was stored for monitoring stays in MLflow.

- **With the session's id, removal works as before.** The pseudonym is made from the id and the
  key; the session itself is not looked up.
- **Without the id, it cannot be done.** The wizard's database no longer has the session, and
  nothing in MLflow names an account, so the session's traces cannot be told from other users'.
  They stay until traces are removed by age. Tell the user so; do not guess from times or wording.

It also needs the pseudonym key that was in use when the traces were stored: a changed key
("Changing Secrets") cuts the link to everything stored before it.

### Steps

Run from `gaik-aiops/`, as a member of the `gaik-aiops` project. MLflow's public address refuses
deletes, so the tool goes through a port-forward. The key is read from the Secret into the
command's environment; it is neither typed nor printed.

1. In a second terminal: `oc port-forward svc/mlflow 5000:5000 -n gaik-aiops`.
2. **List**, which deletes nothing:

   ```bash
   PSEUDONYM_KEY="$(oc extract secret/aiops-pseudonym -n gaik-aiops --keys=key --to=-)" \
     python3 deploy/k8s/stack/overlays/rahti/remove_session_traces.py <session id>
   ```

   It prints the session's pseudonym and every trace MLflow holds under it, with its time and
   experiment, never the text. Compare the number and the times with what the user told you.
   "0 trace(s)" means that nothing of that session is stored: its user did not allow storing, the id
   is another session's, or the traces were stored under an earlier key.
3. **Delete**: the same command with `--apply` at the end. It deletes the traces listed, searches
   again and ends with "Checked: MLflow holds no trace under this session now." If any trace is
   still there it names it and exits with an error; run it again, and look at MLflow's log if that
   repeats.
4. **Confirm**: run the listing of step 2 once more; it says "0 trace(s)".
5. Stop the port-forward. Record the request where the organisation keeps such requests: who
   asked, the session id, the day, and how many traces were deleted. Not the text.

### What this removes, and what it does not

- Removed: the session's traces, with the text of messages and replies on them, their numbers and
  the scores stored on them. Tried on the compose stack: after the delete, neither the traces' ids
  nor their text were left in MLflow's database or its file store, and another session's traces
  were untouched.
- Not touched: the stack's other stores (log and audit records in Postgres, numbers in
  Prometheus). They hold no message text by design.
- A backup or snapshot of MLflow's database or volume taken before the removal still holds the
  traces until it expires. This stack's manifests make none.
- The conversation in the wizard's own database is the session itself; it goes when the session is
  deleted.

## Changing Secrets

`create-secrets.sh` never replaces a Secret. The database passwords are set when Postgres first
starts, so changing `aiops-db` afterwards also needs `ALTER ROLE` in Postgres. A new pseudonym key
gives every user a new pseudonym and cuts the link to earlier events; change it only on purpose.
`aiops-grafana` sets the admin password only on Grafana's first start, but `grafana-setup` keeps
signing in with it. To change it, switch the sign-in form back on (above), sign in as `admin`, change
it in your profile (*Change password*) and switch the form off again, then put the same value in the
Secret and run `oc rollout restart deployment/grafana-setup`; otherwise
`grafana-setup` fails and stops maintaining the *Security* organisation. The sign-in Secrets
`aiops-grafana-signin` and `aiops-mlflow-signin` follow their Keycloak clients: after regenerating a
client's secret in Keycloak, put it in the Secret and restart the Deployment that reads it.

## Quota

The project shares CSC project quota with `gaik`. The stack takes four volumes (26Gi: Postgres 10,
Prometheus 10, MLflow 5, Grafana 1), two image streams, and about 6 CPU and 6Gi of memory in limits.
Check with `oc describe appliedclusterresourcequota`.

## Not yet covered

- Grafana and the Python base image of the two builds still come from Docker Hub, which limits
  anonymous pulls. The base and the compose stack still run Grafana 11.5.2; only this overlay runs
  the patched release.
- The project name `gaik-aiops` is written into `kustomization.yaml` (the namespace and both image
  paths), the Routes' `spec.host` in `routes.yaml`, the image stream names in
  `patch-image-triggers.yaml`, and the default in `create-secrets.sh` (`NAMESPACE`). A project with
  another name needs all of them changed.
- The collector's routes hold experiment ids from its start, so if a project member deletes an
  experiment, its traces fail until `deployment/otel-collector` restarts. The shared sign-in cannot
  delete.
- Alertmanager has no receiver on Rahti yet, so alerts show in Grafana only (M2); `send-test-alert.sh` fires
  a harmless test alert to check that path (`wp5-a1/dashboards-alerting.md`, "Test alert").
