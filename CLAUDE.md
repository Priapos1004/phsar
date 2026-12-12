# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Phsar is a full-stack anime search and rating web application. It combines a FastAPI backend with a SvelteKit frontend, using PostgreSQL with pgvector for semantic vector search over anime data sourced from the official MyAnimeList API (v2).

## Where to find things

This file is the map: what exists, where it lives, how to run it. Depth lives in
the places below, each with one job.

**`.claude/rules/`** — invariants. Loaded automatically, only when relevant.

| Rule | Loads when |
|---|---|
| `workflow.md` — approval, commit blocks, `/ship-block`, authoring style | always |
| `docs.md` — where a fact belongs, how to write it | editing any `.md` |
| `backend.md` — layering, async session, exceptions | backend / test / script Python |
| `database.md` — models, sidecars, indexes, migrations | models / DAOs / alembic |
| `frontend.md` — runes, tokens, tooltips, dialogs, guests | any frontend source file |
| `tests.md` — proving a test guards, teardown, what jsdom can't assert | backend or frontend test files |
| `authoring-rules.md` — how to write a rule, a rubric or a skill, and prove it runs | editing any `.md` under `.claude/` |

**`.claude/agents/`** — the rubrics a pipeline fans out to, one per reviewer.
Changing what a review looks for means editing the rubric, not the skill that
calls it. The prose reviewers `/ship-block` runs enforce `docs.md` and `workflow.md`
and cite the rule behind every finding, so extend those rules first and the
rubric second.

**`docs/features/`** — how a subsystem works **today**, across the modules it spans.
These do **not** load automatically: **read the relevant one while planning** work
that touches its area, before settling on an approach.

| Doc | Covers |
|---|---|
| [scraping](docs/features/scraping.md) | MAL API v2 client, BFS, rate limiting, value translation, skip rules |
| [relations](docs/features/relations.md) | Two-pass classifier, substance gate, split detection, merge signals |
| [curation](docs/features/curation.md) | The admin merge/split/delete queues: candidate lifecycle, sticky dismissal, what deleting costs, blacklisting |
| [jobs](docs/features/jobs.md) | Worker, job kinds, due-tiers, `result_summary` versioning, the sweeps |
| [search](docs/features/search.md) | Embeddings, ranking, anime-view and personal filters, sorting, main-story scoring |
| [ratings](docs/features/ratings.md) | Write guards, watch events, rated states and coverage tiers, the one-fetch scores projection |
| [backups](docs/features/backups.md) | Dump/restore, retention pools, the restorability verdict |
| [spoilers](docs/features/spoilers.md) | Frontier algorithm, visibility cache |
| [readiness](docs/features/readiness.md) | "Can I start this tonight?" — media temporal classes, the per-anime verdict, the standalone rule |
| [watchlist](docs/features/watchlist.md) | Entries and lists, bulk writes and the note target, what the bookmarks and the page read |
| [browse](docs/features/browse.md) | Carousel definitions and filter sets, the resolver, page layouts |
| [navigation](docs/features/navigation.md) | What survives leaving a page and coming back: route, origin, scroll position, filters — and when each resets |
| [galaxy](docs/features/galaxy.md) | The fitted map of every anime: feature blocks, the fit and the warm refit, the rebuild job and its triggers, sector and region names |
| [recommender](docs/features/recommender.md) | The per-user ranking and its nightly audit: natural history and imports, candidates, readiness and what a pick commits to, estimates, verdicts and reasons, the watchlist's history log, serving and exposure |

**`compound-docs/`** — why something changed, dated and frozen; feature docs say how
it works now. [INDEX.md](compound-docs/INDEX.md) lists them by subsystem and by date.

**`docs/ROADMAP.md`** — feature design decisions and the version table.

**Nested `CLAUDE.md`** — what is local to one subtree, loaded when working there:
[services](phsar/app/services/CLAUDE.md), [frontend](phsar/frontend/CLAUDE.md),
[scripts](phsar/scripts/CLAUDE.md). [USER_FLOWS.md](phsar/frontend/USER_FLOWS.md)
specifies user-facing behaviour.

## Commands

All backend commands run from the `phsar/` subdirectory. The database Docker container must be running for tests and the app.

### Backend
```bash
cd phsar

# Run FastAPI (seeds genres + admin user on first start)
uvicorn app.main:app --reload

# Lint
ruff check .
ruff check . --fix    # auto-fix

# Type check (configured in pyproject.toml)
mypy

# Tests (requires running PostgreSQL container)
pytest
pytest tests/routers/test_auth.py           # single file
pytest tests/routers/test_auth.py::test_fn  # single test
PHSAR_TEST_DB=dev pytest                    # against the dev DB, not the suite's own
pytest -n 4                                 # parallel; more workers contend for one Postgres

# To quieten the DEBUG spam, raise the level (--log-cli-level=WARNING). Never
# with -p no:logging: caplog ships in the plugin that flag unloads, so the tests
# taking it ERROR out. -q does not do it either — log_cli in pytest.ini forces
# verbosity back on.

# Database migrations
alembic revision --autogenerate -m "Describe change"
alembic upgrade head
```

Dependencies are split by who installs them: the image takes `requirements.txt`
(runtime) and `requirements-torch.txt` (CPU torch, from PyTorch's index), and never
`requirements-dev.txt` (test and lint tooling). Each is a lock compiled from the `.in`
beside it; a pin is edited in the `.in` and recompiled as `requirements.in`'s header says.
Install commands are in [README.md](README.md).

Dev DB helper scripts (audit, inspect, find, delete) live under `phsar/scripts/` — see [phsar/scripts/CLAUDE.md](phsar/scripts/CLAUDE.md) for the full list. Read-only by default; mutating scripts require `--apply`.

### Frontend
```bash
cd phsar/frontend
bun install
bun run dev -- --open   # dev server at localhost:5173
bun run test            # vitest component tests
bun run check           # svelte-check type check
```

Backend and frontend must run simultaneously in separate terminals.

### Database (Docker)
```bash
# Build production's database image, then start it (use credentials matching your .env)
docker build -t phsar-db phsar/db
docker run --name anime-postgres \
  -e POSTGRES_USER=<DB_USER> -e POSTGRES_PASSWORD=<DB_PASSWORD> \
  -e POSTGRES_DB=<DB_NAME> -v pgdata:/var/lib/postgresql/data \
  -p 5432:5432 -d phsar-db

# Reset database
rm phsar/alembic/versions/*.py
docker exec -it anime-postgres psql -U <DB_USER> -d <DB_NAME> \
  -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
```

### Docker (production parity)
```bash
# Build + run db + backend + frontend containers end-to-end (NOT the dev flow).
cp phsar/.env.example .env
# Fill in the copy's real values first — docker-compose.yml's header says which.
docker compose up --build
```

## Architecture

### Backend (`phsar/app/`)

Layered, with dependency flowing one way: **routers → services → DAOs → models**.
The layering rules and their exceptions are in
[.claude/rules/backend.md](.claude/rules/backend.md).

**`routers/`** — grouped by API prefix (`/admin` is mounted from `admin.py` across
several `admin_*` modules). The live contract is FastAPI's own
`/docs`; the frontend's consumer view is [USER_FLOWS.md](phsar/frontend/USER_FLOWS.md) §13.

| Prefix | Purpose |
|---|---|
| `/auth` | login, register, validate, refresh (sliding session) |
| `/browse` | page carousels, one carousel with its filter sets switched, Discover's moods, the day's spin and an admin's preview of any mood, the galaxy map and a star's neighbours |
| `/search` | `/media` per-entry, `/anime` aggregated, `/anime/uuids` every match, `/mal` |
| `/media` | media + anime detail |
| `/ratings` | rating CRUD, rewatch, scores projection, rated coverage, spoiler visibility, the recommender's history start |
| `/watchlist` | entries + lists (a "list" is a tag) |
| `/users` | settings, export, account deletion |
| `/jobs` | user-triggered scrapes, own-job polling |
| `/library`, `/filters` | recent additions; filter options + genres + the search-token pair |
| `/save`, `/seed` | internal save + seed entry points (not frontend-consumed) |
| `/maintenance` | public status for the pre-warning banner |
| `/admin*` | stats, jobs log, backups, registration tokens, merge/split/delete/completion curation, cron schedulers, galaxy rebuild + group names |

**`services/`** — business logic as module-level async functions; long-lived
stateful components are classes. Per-service notes in
[services/CLAUDE.md](phsar/app/services/CLAUDE.md); subsystem behaviour in `docs/features/`.

**`daos/`** — where SQL belongs. `BaseDAO` gives generic async CRUD; specialized
DAOs own the vector, aggregation and filtering queries. `search_filters.py` holds the shared
filter/order helpers and `media_projections.py` the shared wide-projection columns.
Query invariants are in [.claude/rules/database.md](.claude/rules/database.md).

**`models/`** — SQLAlchemy ORM, 2.0 declarative style (`Mapped[T] = mapped_column(...)`
on a `DeclarativeBase` root). Alongside the canonical tables sit the deliberate
shapes covered by `rules/database.md`: **1:1 sidecars** for operational state
(e.g. `anime_freshness`, `media_relation_edges`, `discover_progress`),
**search tables** holding pgvector embeddings (`anime_search`, `media_search`,
`rating_search`), and **caches** (`user_visible_media`, `recommendations`).

**`core/`** — cross-cutting infrastructure: `config.py` (env), `db.py` (engine),
`db_extensions.py` (each extension brought up to its library's version, ahead of
every migration run), `dependencies.py` (JWT user dep + `require_roles()` + the
cron-bearer factory),
`security.py`, `job_versions.py` (the `result_summary` version registry, and which
of its keys the Jobs Log list projects away),
`logging_config.py`, `maintenance.py` + `maintenance_middleware.py`.

**`exceptions.py`** — every error extends `PhsarBaseError` with a `status_code`, read
by the single handler in `main.py`. `PermanentPhsarError` marks a failure
non-retryable; `TransientUpstreamError` sits outside it and stays retryable.

**`seeders/`** — run from the lifespan: genres, the browse carousels, admin + optional guest user, then
idempotent backfills (settings, default tags, spoiler visibility and its
restricted-user purge, title suffixes, embeddings) before the yield; the backup
self-heal and the catalogue-wide passes (a re-embed when the stored vectors are
stale, the galaxy map's upkeep, relations, merge candidates, split candidates) after it. They re-run every boot and repair derived data. A pass that shares its logic with
a runtime path lives in that path's service instead — merge candidates in
`services/merge_detection_service.py`, shared with the save and sweep paths, for one — so
`main.py`'s lifespan is the full list, not `seeders/`.

**The post-yield order is load-bearing** — `main.py` comments the constraint at the
call site.

### Frontend (`phsar/frontend/`)

SvelteKit with Svelte 5 runes, Tailwind CSS 4, shadcn-svelte. Conventions are in
[.claude/rules/frontend.md](.claude/rules/frontend.md); component, store and theme
detail in [frontend/CLAUDE.md](phsar/frontend/CLAUDE.md).

`lib/api.ts` is the single API client (it handles the maintenance 503),
`lib/stores/` holds auth/settings/spoiler/bell state, `lib/themes.ts` + `app.css`
the theme tokens.

### Maintenance mode

Destructive operations flip a process-wide flag and `MaintenanceGateMiddleware`
returns 503 `{maintenance: true}` for non-allowlisted requests. Two things about it
are easy to break:

- **Middleware order.** `app.add_middleware()` *prepends*, so the last registered is
  outermost. Register the maintenance gate first, then GZip, then CORS — so CORS
  wraps both and a 503 still carries `Access-Control-Allow-Origin`. Without it the
  browser blocks the response, `fetch()` throws, and the user sees a generic error
  instead of the maintenance banner. Pinned by `test_503_carries_cors_headers_for_cross_origin_requests`.
- **It is pure ASGI**, not `BaseHTTPMiddleware` — a short-circuit there doesn't
  compose with CORSMiddleware's send wrapper.

The flag and the scheduled-window pointer are module globals: single-worker
assumption, with a file sentinel or DB row as the documented upgrade path.

## Working With Me

The working contract — approval, commit blocks, the `/ship-block` pipeline, authoring
style — is in [.claude/rules/workflow.md](.claude/rules/workflow.md), loaded every
session. Two points govern the rest:

- **Ask before changing the repo**: commits, pushes, issues, milestones, releases.
- **Every commit goes through `/ship-block`**, enforced by `.claude/hooks/review-gate.sh`.

## Configuration

**Backend, required** — `phsar/.env` with: `DB_USER`, `DB_PASSWORD`, `DB_NAME`,
`ADMIN_USERNAME`, `ADMIN_PASSWORD`, `SECRET_KEY`, `SEARCH_SECRET_KEY`,
`MY_ANIME_LIST_CLIENT_ID` (the scraper fails closed without it). `DB_HOST` and
`DB_PORT` default to `localhost:5432`.

**Backend, optional** — every tunable is documented with its rationale in
[phsar/.env.example](phsar/.env.example), which is the single list. Adding a setting
to `config.py` means adding it there.

**Frontend, runtime** — set as container ENV in production. `phsar/frontend/src/env.ts`
is the single list: what each is for, the fallback local dev runs on, and the ones a
production server refuses to start without.

## Deployment

Self-hosted on a Coolify-managed VM. Images are built in GitHub Actions and pulled by Coolify — the VM is too small (2 vCPU / 4 GB) to survive a SvelteKit build.

### Services

- **`phsar/Dockerfile`** — multi-stage backend. CPU-only torch via `requirements-torch.txt`; sentence-transformers model baked into `/opt/st-cache`; runs as non-root `phsar` (UID 1000); `/backups` created and chowned at build time so a bind-mounted host dir matches. `docker/entrypoint.sh` applies Alembic migrations before exec'ing uvicorn.
- **`phsar/frontend/Dockerfile`** — a Node builder running bun, and a runtime of the adapter-node build and `package.json`, with no `node_modules`.
- **`phsar/db/Dockerfile`** — the production database: the official PostgreSQL image plus PGDG's pgvector at a pinned version.
- **`docker-compose.yml`** (repo root) — all three containers; local parity smoke-testing only, not day-to-day dev.

### Deployment flow

Tag any commit with `v*` (stable `v0.13.0` or preview `v0.13.0-rc1`) and push. `build-images.yml` tags the images `ghcr.io/priapos1004/phsar-<name>:<tag>` only once all of them pass its release gate (its header says what that checks); a failed run publishes no tag, and its summary says why. In Coolify, point each service at the new image tag and redeploy, the database first. Every build applies Debian's and PGDG's latest fixes, so moving the database each release keeps it patched; its data stays in its volume, so a redeploy is a restart, not a restore.

Move the backend and frontend to the same tag whenever a release changes an API **response shape** rather than only adding to it. The frontend is typed against the backend's DTOs with no version negotiation between them, so a mixed pair breaks the affected page outright instead of degrading. An addition is safe in one direction only — a frontend reading a new field breaks against the old backend — so deploy the backend before the frontend.

### Backups — operations

Behaviour (retention pools, the restorability verdict, restart-triggered dumps) is in
[docs/features/backups.md](docs/features/backups.md). What is operational:

- Coolify mounts `/opt/phsar/backups` on the VM to `/backups` in the container. The host directory must be owned by UID 1000 (`chown 1000:1000 /opt/phsar/backups`).
- Admin panel → Backups card covers create, download, delete, rename, restore, upload. Creating is async (202 + `job_uuid`, the bell tracks it); restore stays synchronous, prompts for the admin's username as confirmation, and takes an automatic pre-restore snapshot first.
- Off-host safety net: `scripts/pull-backups.sh user@vm` rsyncs `/opt/phsar/backups/` to a local machine. Run it every couple of months and before any restore.

### Scheduled jobs

Every cron-authed endpoint shares `JOBS_CRON_TOKEN` (Coolify backend env — empty disables all of them, fail closed). The `schedule-*` endpoints are allowlisted through the maintenance gate, so a cron retry mid-sweep authenticates instead of 503'ing; `/admin/backups/auto` is not, because a sweep-window 503 there is a benign no-op. `delay_minutes` is bound to `ge=0, le=1440`, defaulting to 20 — 0 on `schedule-recommender`, which has no banner to count down.

**Recommended Coolify setup — one daily task (~02:30 UTC):**

```
curl -fsS -X POST -H "Authorization: Bearer $JOBS_CRON_TOKEN" \
  "http://localhost:8000/admin/jobs/schedule-nightly?delay_minutes=20"
```

What it enqueues on which night, and in what order: [jobs](docs/features/jobs.md#scheduling).

Individual endpoints stay available for ad-hoc triggers: `POST /admin/backups/auto`,
and `POST /admin/jobs/schedule-{sweep,seasonal,upcoming,recommender}?delay_minutes=N`.

## CI

Every workflow below that gates a pull request is **scoped on push and whole on pull
request**: a push runs only the part of the repo it touched, a pull request runs
everything. The PR side has to stay unfiltered, because a skipped job never reports a
status and a required check that never reports blocks the merge indefinitely.

A push to a branch that already has a PR therefore runs both — the `concurrency`
groups cancel superseded runs *within* an event, but push and `pull_request` carry
different `github.ref` values and so never collapse into each other. That overlap is
the price of pre-PR feedback. Cancelling is disabled on `main`, where it would leave
the branch the README badges track sitting on a cancelled status.

- **Backend Lint** (`backend-lint.yml`): `ruff check .` in `phsar/`
- **Backend Tests** (`backend-test.yml`): `mypy` then `pytest` against the database image built from `phsar/db` — the type check lives in this job because it needs SQLAlchemy's and Pydantic's own types, which only this job installs. pytest builds its database by replaying the migration chain and runs **`alembic check`** against it (`.claude/rules/database.md` says what that guards). pytest runs fewer workers than the runner has vCPUs, and the job caches what it would otherwise rebuild every run
- **Frontend Check** (`frontend-check.yml`): `bun run check` + `bun run test` + `bun run build`. The build step is not redundant with the type check — `svelte-check` reads sources, and only a real adapter-node build proves the bundle still comes out
- **Commit Gate** (`gate.yml`): `.claude/hooks/test-gate.sh`, on `.claude/**`. Its own workflow because the suite needs no project toolchain — it drives the hook against the checked-out tree on whatever the runner ships — and because a red result here means something other than a lint failure
- **Build & Push Images** (`build-images.yml`): the release gate under Deployment flow — tag push (`v*`) or manual dispatch. No cancellation: a tag build must never be superseded
- **Security Scan** (`security-scan.yml`): OSV-Scanner over every lockfile on change and daily; daily, the deployed `:latest` images under the release gate's rule. Findings go to the Security tab. Not a required check: an advisory published against an untouched lockfile would block every unrelated pull request. For the same reason its pull request side is filtered like its push side
- **pgvector Pin** (`pgvector-pin.yml`): weekly, fails once PGDG carries a newer pgvector build than `phsar/db/Dockerfile` pins. Kept out of Security Scan, so a red run there always means a vulnerability
- **CodeQL**: GitHub **default setup** — configured in repo settings, with no file in `.github/workflows/`. Alerts are triaged through `/review-comments`. Not a required check, because its context names are GitHub-managed

GitHub stops every scheduled workflow in a public repo after 60 days without activity, and
fails nothing when it does.

Every action is pinned by commit, and every checkout sets `persist-credentials: false`: no
job runs `git push`, so none needs the token left behind. Dependabot moves the pins, and
only those (`.github/dependabot.yml` says why).

**When Security Scan goes red**, reach sets the deadline. A finding the deployed app
exposes that is known to be exploited, or has a public exploit, is taken up the same day
and fixed within 72 hours; any other high or critical within 14 days; the rest at the next
release. A Debian or PGDG fix ships with a patch tag's rebuild (Deployment flow); a library
fix by recompiling its lock. A finding the app cannot reach gets an exception with its
reason instead, where each workflow's comment says. These deadlines, the scan cadence and
Dependabot's follow the 2026 exploitation data in the
[v0.16.7 compound doc](compound-docs/2026-12-10-v0.16.7-security.md): recheck them at the
start of Q2 2027.

## Lint and type config (pyproject.toml)

Ruff's and mypy's settings are in that file, each with its reason beside it, including the version range a local ruff must fall in. mypy's suppression discipline is an invariant and lives in [.claude/rules/backend.md](.claude/rules/backend.md).

## Test Config

- **Backend** (`pytest.ini`): `asyncio_mode = auto`, so no `@pytest.mark.asyncio` decorators. Tests run against a real database, not mocks: their own `<DB_NAME>_test` (`<DB_NAME>_gwN_test` per worker under `-n`), rebuilt every session (`tests/_database.py`), or the dev DB under `PHSAR_TEST_DB=dev`. Each test rolls back after itself.
- **Frontend** (`vite.config.ts`): Vitest with jsdom and `@testing-library/svelte`; `resolve.conditions: ['browser']` for Svelte 5, applied in Vitest's `test` mode only (`vite.config.ts` says why). SvelteKit's `$app` modules are mocked in `src/tests/setup.ts`.

## License

PolyForm Noncommercial 1.0.0 — free for personal, educational, and non-commercial use.
