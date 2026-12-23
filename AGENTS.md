# gaik-toolkit agent instructions

This repo is public: never commit machine-local paths, usernames or secret-store locations.

## layout

- `implementation_layer/src/gaik/`: the gaik library, published to PyPI; tests in
  `implementation_layer/unit_tests/`.
- `implementation_layer/src/gaik/operations/` and `mcp_server/`: functions over the
  components and the MCP server built on them; outside the packages the gaik-sync audit
  scans, by design.
- `implementation_layer/solution_wizard/`: the Solution Wizard, which mirrors gaik's API
  (see gaik-sync below); v1 and v2 share it. Read its `CLAUDE.md`, whichever agent you
  are, before you change a schema, a PoC template or `SKILL.md`.
- Solution Wizard v2 (`implementation_layer/solution_wizard_v2/`, `implementation_layer/wizard_api/`,
  `implementation_layer/deploy/`, `gaik-aiops/`, the workflows `solution-wizard-v2.yml`,
  `wizard-v2-*.yml` and `aiops.yml`, and the other paths in `WIZARD_OWNED` in
  `.claude/skills/wizard-upstream-sync/scripts/upstream_sync.py`) is developed in the fork
  `NCF-public/gaik-toolkit-configuration-wizard-v2` and arrives in
  `GAIK-project/gaik-toolkit` as a merge of the fork's `release/wizard-v2`, never of an open
  fork pull request. In `GAIK-project/gaik-toolkit`, change it in the fork instead, since an
  edit there conflicts with the next delivery: a fix a delivery needs to pass upstream's
  checks goes into the fork first, and an upstream Dependabot pull request that touches only
  these paths is redone in the fork and closed with a link (one that also updates upstream's
  files stays). An upstream change that breaks it (a test fixture after a provider change)
  may fix it in the same pull request; say so there, so the fork's next sync keeps the fix.
  Running it locally: `implementation_layer/WIZARD-DEV.md`.
- `implementation_layer/toolkit_demo_app/`: the demo, Next.js on bun with a FastAPI
  backend in `api/`, deployed on Rahti.
- `implementation_layer/api/`: a separate, smaller REST API over gaik with its own
  Dockerfile and `openshift/`; not the demo's backend.
- `guidance_layer/website/`: the docs site.

## checks

- Library: `uv sync --all-extras` once, then `uv run pytest -m "not llm"`; a plain
  `uv run` installs neither pytest (the `dev` extra) nor the extras whose tests then skip.
  Tests marked `llm` make real provider calls and need keys. Sync with Python 3.11 or
  3.12 (`--python 3.12`): with 3.14, a dependency of the `finnish-rag` extra has no wheel
  and the sync fails, and `uv run` may then pick another environment's pytest from PATH.
- Demo API, from `implementation_layer/toolkit_demo_app/`:
  `uv run --python 3.11 --with pytest --with pytest-asyncio python -m pytest api/tests -o addopts="" -q`
  (`python -m` puts the demo folder on `sys.path`, so `import api` works).
- Demo API live smoke, from the same folder with the provider keys set:
  `uv run python -m api.smoke`. One small real request per use case (`api/smoke.py`); add a
  check there when the demo gets a new use case.
- Demo front end, from the same folder: `bun test`, `bunx tsc --noEmit` and
  `bun run lint`. CI runs them in the `demo-frontend-tests` job; run them locally
  before pushing a front-end change.
- Solution Wizard, after the same `uv sync --all-extras`:
  `uv run pytest implementation_layer/solution_wizard/tests -m "not llm" -q` (as CI runs
  it; without the marker filter one test starts the real Claude Code CLI).
- Components with real providers: the `component-check` skill
  (`.claude/skills/component-check/`) runs the schema generator, extractor, vision
  extractor, RAG pipeline, tabular agent and vision parser on synthetic invoices with
  each provider whose keys it gets (RAG only where the provider has an embeddings API,
  so not on Anthropic), and can have Claude Code, Codex or Antigravity judge the
  outputs on their own subscription login.
  Before a tag, `gh workflow run live-smoke.yml -f providers=azure` runs it with the
  release smoke checks on a branch; it is not the release gate.
- Workflows: actions are pinned to commit SHAs with a version comment, checkouts set
  `persist-credentials: false`, and token permissions are granted per job. The
  `Workflow security` job (zizmor) fails on medium or higher findings.

## Claude Agent SDK

The Solution Wizard's interactive runner (`run_wizard_interactive.py`, with its tool guard
`agent_tool_guard.py`) and the demo's `api/routers/solution_wizard.py` drive Claude Code
through `claude-agent-sdk`. Before changing their options, hooks or permissions, read the
current docs (index: https://code.claude.com/docs/llms.txt) and the installed SDK's
`ClaudeAgentOptions`: defaults change between versions. For example, `setting_sources`
left unset loads the user's, project and local settings, and `env` is merged over the
parent's environment.

## who owns a change

The person who asked for a change owns it, also when an agent wrote it. They read the
diff before it reaches `main`, by pull request or by direct push, and answer for it
afterwards. An agent's review helps; it is never the approval.

- An agent ends its work with the commands it ran and what they returned, what it did
  not check, and what the owner should look at first.
- CI checks a direct push to `main` only after it has landed, so run the checks above
  before pushing. Open a pull request instead for the paths in `.github/CODEOWNERS`
  and for anything the pull request template calls high risk.

## reviewing a change

Read `REVIEW.md` before reviewing a pull request or a diff here: what matters in this
repository, how a finding is reported, and which findings hold a merge.

## software components and modules (ask first)

Ask before changing the toolkit's software components or modules
(`implementation_layer/src/gaik/`, for example the schema generator, extractor,
transcriber or LLM layer), and wait for the answer: a fix, a refactor, a test-driven
tweak and a workaround for something seen in a demo all count. A request that already
names the change is that approval, for example "fix issue #360" or "change the
extractor's date rule": it covers what that request needs and nothing else. Ask again
before you change or commit anything in a component that the request did not name.

If a demo problem seems to come from a component, describe the cause and propose the
change, and offer a fix in the demo code (`toolkit_demo_app/`) that leaves the component
as it is.

## formatting

CI fails on `ruff format --check implementation_layer/` (ruff 0.14.10). Run
`uvx pre-commit install` once per clone so `.pre-commit-config.yaml` formats staged
Python files at commit time; keep its `rev` in step with the version in `test.yml`.

## gaik-sync (keep the Solution Wizard in step with gaik)

The Solution Wizard (`implementation_layer/solution_wizard/`) mirrors gaik's API in a
component registry, reference cards and selection guidance. When gaik changes they drift
silently, and the wizard generates blueprints or PoCs that fail at runtime.

After a change to gaik's public surface, remind the user to run the `gaik-sync` skill and
offer to run it. That covers adding, removing or renaming a component, module or
behaviour-changing option; changing constructor params, the primary method or its return
shape; changing a pip extra, providers or artifact types; a new subsumption; and bumping
gaik. The skill proposes changes and edits wizard assets only after approval. A quick
read-only check: `uv run python .claude/skills/gaik-sync/scripts/audit_registry.py`.

Run `uv sync --all-extras` first, and run the audit and wizard tests through `uv run`.
Components swallow a missing optional dependency in `__init__.py`, so a missing extra
makes a class silently absent: the audit reports false `removed` drift and the tests skip
checks they appear to run.

## agent-skills (the published agent plugin)

`implementation_layer/no-code-assets/agent-skills/` holds every agent skill under `skills/` as one plugin, installed by Claude Code, Codex, Copilot and VS Code through
the repository root's `.claude-plugin/marketplace.json` (Codex reads
`.agents/plugins/marketplace.json`), and its skills quote gaik's API.

- Bump `version` in both `plugin.json` and
  `.claude-plugin/plugin.json` in that directory with any change under it: each
  client caches an install under the version it read.
- `implementation_layer/unit_tests/test_agent_plugin.py` fails when gaik renames a name a
  skill quotes; fix the skill in the same change. It checks names only, so a change in
  behaviour needs a read of the skill that describes it.

## no-code assets (skills and prompts)

`implementation_layer/no-code-assets/` holds the prompts and the agent skills plugin,
`agent-skills/`. The demo app's `/skills` and `/prompts` pages serve a generated copy of
them, because its image is built from `toolkit_demo_app/` alone. After changing a skill,
a prompt, the plugin or `no-code-assets/catalog.json`, run
`uv run python implementation_layer/toolkit_demo_app/scripts/build_no_code_catalog.py` and
commit `lib/no-code/catalog.generated.json` and `public/downloads/skills/`;
`test_no_code_catalog.py` fails while they are stale.

## toolkit_demo_app

Its rules are in `implementation_layer/toolkit_demo_app/AGENTS.md`: read them before you
change, review or deploy the demo. They cover who may call what (`proxy.ts` and the
ownership of results), the gaik pin and the deployment on Rahti: push `main` to
`deploy/demo-app`, never `oc apply` the manifests in `openshift/`.

## docs site (GitHub Pages)

`.github/workflows/pages.yml` publishes `guidance_layer/website` (Fumadocs, pnpm) to
https://gaik-project.github.io/gaik-toolkit/ on every push to main that touches it.
`content/docs/<path>.mdx` is served at `/gaik-toolkit/<path>/`, with no `/docs` segment.
Link that page, not the MDX file; the old docs host `gaik-toolkit.2.rahtiapp.fi` is gone.

## graphify (optional)

`graphify-out/` holds a committed knowledge graph. If the `graphify` CLI is installed,
prefer `graphify query|path|explain` for codebase questions and run `graphify update .`
after code changes. If it is not installed, use normal search and do not mention it.
Invoke `/graphify` only when that skill is listed. Dirty `graphify-out/` files are
expected.

## release certification (required before every tag and PyPI release)

- Every version tag/release requires real authenticated component tests, not only
  imports, mocked calls, or the presence of API keys. Before tagging, set
  `implementation_layer/solution_wizard/gaik_validated_version.txt` to the planned
  version and commit it with the intended release. The tag's publish workflow runs
  `uv run python scripts/release_check.py --live --version X.Y.Z` with Azure and publishes
  only when it passes, so a second full run on your machine is needed only when CI is not
  green for that commit (`docs/releasing.md`). The command runs
  all-extras sync, offline tests, wizard tests/audit, package validation, and bounded
  live component checks. A passing sanitized `results/release-check.json` must name
  the exact commit and planned version. Rerun after any tracked release change.
- Set `RELEASE_PROVIDERS` and explicit `RELEASE_<PROVIDER>_MODEL` model/deployment IDs,
  and for Azure and OpenAI also `RELEASE_<PROVIDER>_TRANSCRIPTION_MODEL` (the live
  transcription check needs ffmpeg on PATH).
  Text-to-speech is checked only when `RELEASE_<PROVIDER>_TTS_MODEL` names a speech
  model (Azure: with `TTS_ENDPOINT` of that deployment); CI sets neither, so its report
  says "not configured".
  Check current official model documentation/catalogs before choosing IDs; do not
  assume a model name in an old example is current. Every changed provider/model
  family and every newly added provider needs a sanitized live smoke report before
  tagging. The normal matrix is representative; exhaustive catalog evaluation is
  separate and must not automatically run on every release.
- CI always requires Azure plus any providers selected in `RELEASE_PROVIDERS`.
  Missing selected credentials, timeouts, skipped required checks, and invalid model
  output fail the gate. Do not turn these into a pass or bypass the gate to publish.
  Aitta and other optional providers can be certified locally; do not require a
  permanently valid Aitta token for unrelated releases.
- `publish.yml` calls the test workflow with `release_gate: true`; publishing depends
  on that complete workflow succeeding. Do not tag, upload to PyPI, or deploy the
  demo until the applicable certification passes. Keep credentials, raw provider
  errors, and personal documents out of reports; use the synthetic fixtures.
- The same release job then runs the `component-check` skill on Azure (every case in its
  `cases.json`); a failed case blocks the publish like the certification does. Run it,
  or `gh workflow run live-smoke.yml`, before tagging so that the tag does not find a
  failure first.
- Once the release is on PyPI, bump the demo's gaik pin in
  `implementation_layer/toolkit_demo_app/api/requirements.txt` and rewrite its lock
  (`scripts/lock_api_requirements.sh`). From the release PR, which sets
  `gaik_validated_version.txt`, until this bump lands, CI's `demo-api-tests` stays red
  (`test_the_demo_pins_no_older_gaik_than_the_wizard_is_validated_for`); that is expected.
- Once a release is on PyPI, offer to take it into the Solution Wizard v2 fork with the
  `wizard-upstream-sync` skill: one checked pull request to the fork's `develop`. v2's
  images here pin the older gaik until that sync comes back with the next delivery; the
  release gate leaves their pin check to `solution-wizard-v2.yml`, which stays red on a
  wizard change until then.
