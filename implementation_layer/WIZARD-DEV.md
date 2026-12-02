## Quick start

### Option A — Docker (full stack) — **suositus (persistenssi + BPMN)**

Tämä on demojen ja review’n polku: Postgres-sessiot, BPMN wizard_api:n kautta.

```bash
cd implementation_layer/wizard_api
./scripts/dev-stack.sh
```

Tai edellinen tapa:

```bash
cd implementation_layer/wizard_api
export NEXT_SERVER_ACTIONS_ENCRYPTION_KEY=dev-compose-encryption-key-32chars!!
docker compose up --build
```

UI http://localhost:3000 · API http://localhost:8100

**Chat ja Azure Foundry:** kopioi `wizard_api/.env.example` → `wizard_api/.env` ja täytä
`CLAUDE_CODE_USE_FOUNDRY=1`, `ANTHROPIC_FOUNDRY_API_KEY` ja `ANTHROPIC_FOUNDRY_RESOURCE`
(resurssin nimi, ei URL). Foundry-resurssilla pitää olla deployment nimeltä
`claude-sonnet-4-6`, tai aseta `ANTHROPIC_MODEL` deploymentin nimeksi. Compose vie
`wizard-api`:lle vain nämä neljä muuttujaa; muutoksen jälkeen `docker compose up -d wizard-api`.
Oireet ja syyt: ks. kohta 8. Portit kuuntelevat vain `127.0.0.1`:ssä.
Jos olet rakentanut stackin ennen tätä muutosta, rakenna se kerran uudelleen (`docker compose up --build`):
vanha `wizard-ui`-image on käännetty ilman dev-loginia, eikä pelkkä `docker compose up` rakenna sitä uudelleen.

**Windows:** käytä tätä Docker-polkua. Option B ja C (API suoraan koneella) vaativat
Linuxin, macOS:n tai WSL:n, koska `wizard_api` käyttää `fcntl`ia ja `os.O_NOFOLLOW`ia.

**Pysäytys:** `docker compose down` (data säilyy volumeissa)  
**Logit:** `docker compose logs -f wizard-ui` / `wizard-api`

---

## Manuaalinen testaus (Sprint 1 demo)

### 1. Käynnistys

```bash
cd implementation_layer/wizard_api
./scripts/dev-stack.sh
```

Varmista:
- http://localhost:8100/health → `{"status":"ok","version":"…"}`
- http://localhost:3000/login → kirjautumissivu

### 2. Kirjautuminen

Kirjaudu jollakin paikallisista dev-tunnuksista. Ne on määritelty tiedostossa
`solution_wizard_v2/lib/auth.ts`, ja ne toimivat vain paikallisesti (`NEXT_PUBLIC_DEV_AUTH=true`, ei tuotantobuildissa).
Omat tunnukset voi antaa muuttujalla `WIZARD_DEV_USERS`.

Docker-stackissa `NEXT_PUBLIC_DEV_AUTH=true` — ei Supabasea.

### 3. Uusi sessio (US-S1-01)

1. Etusivulla: kirjoita session nimi → **Aloita uusi**
2. Avautuu wizard-näkymä (chat + työtila + vaiheet)
3. Klikkaa **Seuraava vaihe →** pari kertaa
4. Kirjoita chat-viesti → **Lähetä** — wizardin agentti vastaa Azure Foundryn kautta (SSE); ensimmäinen vastaus käynnistää agentin, noin puoli minuuttia

### 4. Jatka myöhemmin (persistenssi)

1. Sulje välilehti tai selain
2. Avaa http://localhost:3000 uudelleen ja kirjaudu
3. Sessio näkyy listassa **Aiemmat sessiot**
4. Avaa sessio → sama vaihe, chat ja blueprint

### 5. API-restart (kuten #11-testi)

```bash
cd implementation_layer/wizard_api
docker compose restart wizard-api
# odota ~5 s, avaa sessio uudelleen selaimessa
```

Tilan pitäisi säilyä Postgresissa.

### 6. API suoraan (valinnainen)

```bash
# Luo sessio
curl -s -X POST http://localhost:8100/sessions \
  -H 'Content-Type: application/json' \
  -d '{"user_id":"dev@gaik.local","title":"curl-testi"}' | jq .

# Hae (korvaa SESSION_ID)
curl -s http://localhost:8100/sessions/SESSION_ID | jq .
```

### 7. Mock-tila vs. API-tila

| Ympäristö | `WIZARD_API_URL` | Sessiot | Persistenssi + BPMN-edit |
|-----------|------------------|---------|--------------------------|
| Docker Compose (`dev-stack.sh`) — **suositus** | asetettu | Postgres, UUID-sessiot | ✅ oikea polku (demo / review) |
| Paikallinen API + UI | `http://localhost:8100` | Postgres | ✅ sama kuin Docker |
| `npm run dev` ilman API:a (**UI-only**) | ei | In-memory mock (`ses_chatbot` jne.) | ❌ ei täytä tuotevaatimusta |

**Tuotevaatimus** (sessiotallennus + muokattava BPMN ↔ JSON): aina **API-tila**.  
UI-only on vanha Sprint 1 -pikatie UI-kokeiluun — ei demoon, ei asiakasreviewiin.

**Stack E2E** (Postgres + molemmat käyttäjät + API-restart): `cd implementation_layer/wizard_api && ./scripts/docker-test.sh --step stack-e2e`

### 8. Ongelmatilanteet

| Ongelma | Ratkaisu |
|---------|----------|
| Portti 5432 varattu | `docker ps` — sammuta toinen Postgres tai `POSTGRES_HOST_PORT=5433 docker compose up` |
| UI ei lataudu | `docker compose logs wizard-ui` |
| Tyhjä sessiolista API-tilassa | Normaalia ensimmäisellä kerralla — luo uusi sessio |
| Chat ei vastaa | Varmista että olet kirjautunut; tuotanto-UI Dockerissa (ei `next dev`) |
| "Vastauksen striimaus epäonnistui." | `docker compose logs wizard-api`: `Not logged in · Please run /login` = Foundry-muuttujat puuttuvat `wizard_api/.env`:stä; `There's an issue with the selected model` = resurssilla ei ole sen nimistä deploymentia (`ANTHROPIC_MODEL`) |
| Chat vastaa mock-viestillä | `WIZARD_AGENT_CHAT` on `false` (Compose) tai puuttuu (`.env.local`, Option B) |
| BPMN “Failed to load” / 500 UI-onlyssa | Aja `./scripts/setup.sh` (`.venv` + pydantic) **tai** käytä API-tilaa (`WIZARD_API_URL`) — suositus: API |
| BPMN OK API-tilassa, 500 UI-onlyssa | Odotettua ilman setupia: UI-only spawn `python3` + `solution_wizard`; API generoi BPMN:n itse |

---

### Option B — Local dev (API + UI separately)

Ei Windowsilla natiivisti: käytä Windowsilla Option A:ta.

```bash
# 1. Backend
cd implementation_layer/wizard_api
./scripts/setup.sh          # once
./scripts/dev-api.sh        # Postgres + API on 127.0.0.1:8100

# 2. Frontend (new terminal)
cd implementation_layer/solution_wizard_v2
./scripts/setup.sh          # once (npm + .venv/pydantic for BPMN scripts)
cp .env.example .env.local
# Edit .env.local: NEXT_PUBLIC_DEV_AUTH=true, WIZARD_API_URL=http://localhost:8100
# and WIZARD_AGENT_CHAT=true (the chat then goes to the API's agent, not the mock)
npm run dev -- --hostname 127.0.0.1   # http://localhost:3000
```

Kuten Docker-stack, API ja UI kuuntelevat vain `127.0.0.1`:ssä: dev-login, ei
palvelutokenia, ja agentti käyttää kehittäjän omaa Foundry-avainta (`next dev`
kuuntelisi oletuksena kaikissa verkkoliitännöissä).

### Option B2 — UI only (`npm run dev`, mock sessions) — ei demoon

**Älä käytä demoon tai asiakaskatselmointiin.** UI-onlylla ei ole Postgres-persistenssiä;
BPMN-editin “oikea” tallennuspolku on wizard_api.

Ilman `WIZARD_API_URL` Next spawnataan Python
(`scripts/generate_bpmn_from_v2.py` → `solution_wizard` + **pydantic**).
Järjestelmän `/usr/bin/python3` usein ilman pydanticia → 500 / “Failed to load BPMN”.

Jos silti tarvitset UI-onlyn paikalliseen UI-kokeiluun:

```bash
cd implementation_layer/solution_wizard_v2
./scripts/setup.sh          # npm ci + .venv + pip install -r requirements-bpmn.txt
cp .env.example .env.local
# Edit .env.local: NEXT_PUBLIC_DEV_AUTH=true; leave WIZARD_API_URL commented out
npm run dev
```

Optional: `WIZARD_BPMN_PYTHON=/path/to/python` (pydantic asennettuna).  
API-tilassa (`WIZARD_API_URL` asetettu) UI **ei** spawnaa Pythonia BPMN:ään — generointi on wizard_api:ssa.

### Option C — One script (API + UI, no Docker UI image)

```bash
cd implementation_layer
./wizard_dev.sh
```

Login (dev): one of the local dev accounts in `solution_wizard_v2/lib/auth.ts`

---

## Tests

### All tests in Docker (recommended before PR)

Run in **your own terminal** so output streams live (Cursor agent runs may look stuck):

```bash
cd implementation_layer/wizard_api
./scripts/docker-test.sh
```

Progress lines look like `[08:24:01] >>> Backend tests (pytest)` with elapsed seconds on each step.
First image build (npm + Playwright) can take several minutes — later runs use cache.

Run one stage only:

```bash
./scripts/docker-test.sh --step api    # pytest
./scripts/docker-test.sh --step ui     # vitest + lint + build
./scripts/docker-test.sh --step e2e    # Playwright (starts mock UI, polls health every 5s)
```

From the UI package:

```bash
cd implementation_layer/solution_wizard_v2
npm run test:docker
```

### Local (without Docker test images)

```bash
# Backend unit/integration, against a test database of their own
cd implementation_layer/wizard_api
docker compose exec postgres createdb -U wizard wizard_test   # once
# 5432 is the compose Postgres's host port unless you set POSTGRES_HOST_PORT
export WIZARD_DATABASE_URL=postgresql+psycopg://wizard:wizard@localhost:5432/wizard_test
pytest -v

# Frontend unit tests
cd implementation_layer/solution_wizard_v2
npm run test

# Frontend E2E (Playwright, mock mode)
npm run test:e2e

# All UI tests
npm run test:all
```

The backend tests delete every session, blueprint version and usage row after each
test, so they stop before the first test when the database they reach is not a test
database: its name must have `test` as a word in it, like `wizard_test`. With
`WIZARD_DATABASE_URL` unset they would use the stack's own `wizard` database, which is
refused. When no database answers they run, and the tests that need Postgres skip. A
test database at an older Alembic revision, or with tables made from older models, also
stops the run, with the command that brings it up to date. `docker-test.sh --step api`
drops and creates `wizard_test` before every run, so it starts from an empty database
even after a local run left tables there.

CI runs `.github/workflows/solution-wizard-v2.yml` on changes to wizard_api / solution_wizard_v2,
and `.github/workflows/wizard-v2-format.yml` checks the format of all of `implementation_layer/`,
as upstream's `test.yml` does for a delivery.

---

## Lint

```bash
cd implementation_layer/solution_wizard_v2
npm run lint

cd implementation_layer/wizard_api
ruff check . && ruff format --check .

# from the repository root, as wizard-v2-format.yml and upstream's test.yml
uvx ruff@0.14.10 format --check implementation_layer/
```

---

## Security

See the repository's [SECURITY.md](../SECURITY.md).
