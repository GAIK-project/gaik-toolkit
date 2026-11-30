# Quickstart: send traces to the stack

For anyone writing instrumentation (hooks in toolkit components, an application's own spans). The
producer side of the contract is OpenTelemetry over OTLP/HTTP to the collector, nothing else: no storage
product in the producer, no direct calls to MLflow, Postgres or Prometheus.

## 1. Start the stack

Needs Docker (Colima on macOS: the clone must be under your home directory, which is what Colima
shares with its VM).

```bash
docker compose -f deploy/compose/docker-compose.yml up -d --build --wait
```

| Service | Address | What for |
|---|---|---|
| Collector (OTLP/HTTP) | `http://127.0.0.1:4318` | Where producers send |
| Collector, the wizard API's own way in | `http://127.0.0.1:4321` | Where the wizard API sends, with its token (below) |
| MLflow | `http://127.0.0.1:5000` | Traces, later evaluations and feedback |
| Grafana | `http://127.0.0.1:3000` (`admin` / `admin-local-only`) | Service health, alerts |
| Prometheus | `http://127.0.0.1:9090` | Metrics derived from spans and logs |

## 2. Send an example

```bash
uv run wp5-a1/examples/send_llm_call.py
```

It sends a component run (parent span) with one model call (child span). Open MLflow, experiment
*example-producer*, and the trace is there with its tokens and cost, the identity replaced by `enduser.pseudo.id`
and the prompt gone.

## 3. Point your own code at it

Standard OpenTelemetry environment variables, no GAIK-specific switch needed:

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318
export OTEL_SERVICE_NAME=my-component
```

Each application gets its own MLflow experiment, named after `OTEL_SERVICE_NAME`, when the name is
listed in `MLFLOW_EXPERIMENTS` (see `deploy/compose/docker-compose.yml`); anything else lands in
*Default*. To add one:

```bash
MLFLOW_EXPERIMENTS=wizard-v2-api,wizard-v2-web,gaik-poc,example-producer,my-component docker compose -f deploy/compose/docker-compose.yml up -d --wait
```

An application that runs in more than one environment names it, and all of them share the
experiment. MLflow keeps it as a tag of each trace (search ``tags.`deployment.environment.name` =
'staging'``), and the Grafana dashboards and alerts split by it:

```bash
export OTEL_RESOURCE_ATTRIBUTES=deployment.environment.name=staging
```

## What the collector does to every span

Before any destination sees it (`deploy/compose/otel-collector.yaml`, `transform/privacy` and, for
the last two names, `transform/text-drop`):

- `enduser.id` becomes `enduser.pseudo.id` (keyed hash); the raw value is deleted
- `client.address` is masked to /24 (IPv4) or /48 (IPv6)
- `gen_ai.input.messages`, `gen_ai.output.messages`, `gen_ai.prompt*`, `gen_ai.completion*`,
  `mlflow.spanInputs` and `mlflow.spanOutputs` are dropped

So producers send the identity as it is and keep content off by default; the collector is the second
line of defence, not the only one.

One producer is excepted from one rule: `mlflow.spanInputs` and `mlflow.spanOutputs` pass from
`wizard-v2-api`, on its chat turn span and its chat request span only. The wizard API sends them, the text of a chat message and its reply, only for a
session whose user allowed storing that text. Its `gen_ai.*` content attributes are dropped like
everyone's.

The collector does not take a producer's word for being the wizard API: `service.name` is whatever
the sender writes. The wizard API has a way in of its own, port 4321, which asks for a token no
other producer is given. What comes in there goes through a pipeline of its own, the only one that
keeps the two attributes; what comes in anywhere else has them dropped from every span, whatever the
data says about itself (`transform/text-wizard-api` and `transform/text-drop`). So the same spans
sent to port 4318 under the name `wizard-v2-api` lose their text. A wizard API run against the
compose stack sends to its own way in with the stack's local-only token:

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4321
export OTEL_EXPORTER_OTLP_HEADERS=Authorization=Bearer%20wizard-api-local-only
```

Another producer that is to store content needs the same decision by its users, and a way in, a
token and an entry pipeline of its own, like the wizard API's.

## Names

- OTel GenAI semantic conventions where they exist: `gen_ai.operation.name`, `gen_ai.system`,
  `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`
- `gaik.*` for the rest: `gaik.event.class` (`llm_call`, `evaluation`, `feedback`), `gaik.component`,
  `gaik.run.id`, `gaik.config.blueprint_version`, `gaik.cost.eur`

On a trace's root span (the one with no parent), `gaik.config.blueprint_version` also becomes an MLflow
trace tag of the same name (`transform/session` in the collector), so the trace search compares
versions: ``tags.`gaik.config.blueprint_version` = '2'``. A trace whose root span does not name it has no
tag, even when spans under the root do. The number is the producer's version row (for the wizard, the
session's active version), not an identity of the content: two numbers can hold the same configuration,
and one number can cover changes that made no new version.

The wizard's sessions get four more tags the same way, so MLflow compares them by wizard version,
model, reasoning level and environment:

| Tag | From | Example filter |
|---|---|---|
| `service.version` | resource attribute (the wizard's `APP_VERSION`) | ``tags.`service.version` = 'wizard-v2-0.5.2'`` |
| `deployment.environment.name` | resource attribute | ``tags.`deployment.environment.name` = 's4'`` |
| `gaik.agent.model` | root span attribute | ``tags.`gaik.agent.model` = 'claude-sonnet-4-5'`` |
| `gaik.agent.reasoning` | root span attribute (`default` when the agent was given no level) | ``tags.`gaik.agent.reasoning` = 'high'`` |

The version is what the deploy script's `git describe` gives: the release tag on a release build
(`wizard-v2-0.5.2`, or `wizard-v2-0.5.2-3-g<sha>` for commits after it) and the short commit SHA on a
build from `develop`.

MLflow makes every resource attribute a trace tag by itself; the two `gaik.agent.*` attributes have a
rule in `transform/session`, like the blueprint version.

The `gaik.*` names are a **draft** until the event schema v1 is agreed; the example and this list change
with it.

## Check your change

```bash
cd shared/collection/sink && uv run --python 3.12 --extra dev pytest -q
```

The stack tests run against the compose stack and are skipped when it is not running. CI runs the same
tests against a fresh stack on every pull request.
