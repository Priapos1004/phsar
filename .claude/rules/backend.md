---
description: Backend invariants — layering, async session rules, exceptions, and how to trigger operational jobs.
paths: "phsar/{app,tests,scripts}/**/*.py"
---

# Backend rules

## Layering

`routers → services → DAOs → models`. **Business logic** lives in services as
module-level async functions; long-lived stateful components are classes
(`MalScraper`, `JobWorker`, `ProgressReporter`). DAOs extend `BaseDAO` and
delegate to `get_by_field()` where it fits.

A thin read endpoint with no business logic may call a DAO directly rather than
grow a pass-through service — `routers/library.py` and `GET /jobs/mine` do. The
test is fetch-and-return with nothing in between; passing `current_user.id` as a
filter still counts, since it branches on nothing. A quota, an ownership check
that can raise, or a write is business logic and belongs in a service.

Where a router owns a write anyway, it **argues the case in its module
docstring** — that is the bar, and the reason the cron scheduler's enqueue is
allowed to sit next to its endpoints while the user-facing one is not.

The reverse shape exists too — services that execute statements against the
session instead of going through a DAO. It is **tolerated where it already is,
not a pattern to copy**: new SQL goes in a DAO. Assume you are outside the
exception rather than inside it, because the cases that stay are narrow and
argue for themselves at the call site — DDL that has no ORM expression, an
aggregation that exists to be one query, or a write whose transaction boundary
would break if a DAO owned it.

**Seeders reach the model layer directly too**, outside `routers → services →
DAOs`. They run at startup and are also invoked directly by a router and
by services, so treat them as a backfill layer that may reach the session, not as
services with a different name. **A seeder does not own its transaction** — it
leaves the commit to whoever called it, so that a caller can batch several into
one. That is why a handler invoking one ends in a bare `db.commit()`.

**A seeder whose rows the code looks up by key also runs in
`backup_service.restore_backup`, beside `seed_browse`** — `pg_restore` swaps the rows
without a reboot, so a key added since the dump stays missing until the next boot.

## Async — the two that bite

- **Never `asyncio.gather` coroutines that share one `AsyncSession`.** An
  AsyncSession cannot multiplex concurrent operations; `gather` corrupts
  in-flight query state, so session work runs sequentially. Pure-CPU coroutines
  that never touch the session (an embedding encode via `to_thread.run_sync`)
  are safe to gather. Canonical "don't" in `seasonal_sweep_dispatcher.py`;
  failure mode in `compound-docs/2026-05-09-v0.14.0-content-pipeline.md`.
- **Every relationship is `lazy="raise"`.** Load related rows explicitly with
  `selectinload` in the DAO query; an implicit lazy access raises rather than
  silently emitting a query. The same applies at column grain when a query
  deliberately omits a column: `defer(..., raiseload=True)`, so a path that
  forgot about it faults instead of emitting one lazy load per row.

## It has to type-check

Annotations are not demanded — `disallow_untyped_defs` is off. Annotate where the type
tells a reader or the checker something; skip it where it would only restate the
obvious. **Always annotate a return value other code binds**, though: an unannotated
return makes the binder `Any`, which silently unchecks every method called on it, even
the fully typed ones. Model-side rules live in `database.md`; what matters here is what
the service and DAO layers do with them.

**There is no per-module error suppression, and adding some is not the fix.** The
config carries no `ignore_errors`, so a module cannot be quietly excluded. A
suppression is a single `# type: ignore[code]` on the line that needs it, with the
reason next to it — and `warn_unused_ignores` is on, so one that stops being needed
becomes an error rather than lingering.

**Prefer narrowing the value to widening the signature.** Most findings are a
nullable value reaching a parameter that cannot take one, and the right answer is
usually a guard that says what the code already assumes: `if x is None: raise`
where a miss is a real failure, an early `continue` where the case is empty and
uninteresting, or an `assert` with the invariant named where the checker has merely
lost a narrowing it cannot follow. Widening the parameter to `| None` is right only
when the callee genuinely handles it — `vector_embedding_service` takes
`str | None` because a media really can have no description.

**A `.get()` always adds `| None`.** On an untrusted upstream payload, type the
payload `dict[str, Any]` so reads are `Any`; on a dict whose key is known to exist,
index it, so a missing key is loud at the source rather than a `None` travelling on.

## Every request value is bounded

Text has a pattern and a maximum length, a number both ends, a list a maximum; an unbounded value
can be one Postgres refuses, which ends in a 500. Build on the types in `common_schema.py`. Pinned by
`test_every_input_has_a_limit`, which walks the inputs in the API docs, so a handler reading `Request`
itself has to bound its own. A new limit also joins a table of refused values: beside that test, or
`OUT_OF_BOUNDS_FILTERS` for a search filter's.

`main.py` caps the body as a whole. A route that takes more sets its own `max_body_size` and reads the
body in its handler; the backup upload in `routers/admin.py` says why.

## A constrained param type goes inside `Annotated`

`query: SearchQuery = Query(default="")` silently drops the type's
`StringConstraints` — the strip and the length cap — so the endpoint takes any
string. Write `query: Annotated[SearchQuery, Query(...)] = ""`, or no `Query` at
all. Pinned by `test_out_of_range_is_rejected`, whose `url` list a new search route
joins.

A model built from loose params inside a dependency refuses a value too late: its error is a 500,
not a 422. So the search filters' model is the routes' query params itself
(`Annotated[CatalogueSearchFilters, Query()]`), and a filter is declared once, with its bound, there.

## A row's id goes in the query

A route never takes a row's identifier, a uuid or a backup filename, in its path:
`GET /media?media_uuid=`, not `/media/{uuid}`. Coolify's traffic analytics drops the query
string and lists each distinct path separately, so an id in the path splits one route into
an entry per id. A name from a closed set the app defines, such as `/browse/{page}`,
stays in the path, because it cannot fan out. Where dropping the id would land on a list
route's path and method, the route takes a fixed sub-path instead, such as
`GET /admin/jobs/detail`. Pinned by `test_no_route_takes_an_id_in_its_path`, whose
allowlist a new closed-set route joins.

## A write stamps `modified_at`

`onupdate` runs only through SQLAlchemy, so an `on_conflict_do_update` names the column in its
`set_` and raw SQL sets it by hand. The recommender's catalogue cache keys on these stamps
(`RecommendationDAO.catalogue_key`): a write that skips one can serve every user a stale catalogue.

## A user's writes queue

Code that writes a user's ratings, watchlist or lists, a row that goes with them (a note's vector,
say, or the spoiler cache), or one that points at them (the history start, say), calls
`UserDAO.lock` before it reads the user's rows it decides on, and builds its answer before the
commit that releases it. Otherwise two writes at the same moment, from a double click, two tabs or a
background pass, act on the same old read: one ends in a 500, or stores the older state over the
newer one without an error. Deleting the account takes the lock too, then the ranking's state row.
A pass over many users commits after each, so it never holds more than one user's lock.

The lock raises when the user is gone, as the ranking's own (`RecommendationDAO.lock`) does. In a
request that is the right 401; a pass over many users catches it and goes on.

No lock is taken by a write while nobody else can write for the user, as at registration; by a boot
backfill that only adds a missing row; by deleting media from the catalogue, whose cascade reaches
many users' rows in one transaction; or by the stored recommendations, which each read checks
against their inputs.

Pinned by `test_concurrent_writes.py`, which a new such write joins.

## Exceptions

Extend `PhsarBaseError` with a `status_code` class attribute — one handler in
`main.py` reads it. `PermanentPhsarError` marks a failure non-retryable, which is
what stops the job bell offering retry on a deterministic failure.

**An expected absence is an answer, not an error.** A read whose subject may not exist
yet, such as the caller's rating of a media, returns 200 with the field null
(`MediaRating`), never a 404; a 4xx means the request itself is wrong. Null goes inside
an object, not bare, so the answer can gain a field without a breaking shape change.

## Name lists sort A→Z ignoring case

Studio, genre and source names reach the UI sorted from two places — SQL `ORDER BY`
and Python `sorted()` — and both must agree. The database collates `en_US`, which ignores
case ("MAPPA", "ufotable", "Zexcs"), while Python's default sort puts every capital before
every lowercase letter. So a Python sort of names takes `key=str.casefold`.

`casefold` matches the collation on case only — `en_US` also discounts punctuation and
spaces at its first level — so names differing in punctuation may still order slightly
differently between the two. Case is the difference a user notices.

## Roles

Three: `admin` (full access), `user` (read + write), `restricted_user` (a read-only
guest — browse and search, no writes).

**Every non-admin write endpoint gates on `require_user_or_admin`**, so a guest
gets 403. Admin endpoints gate on `require_roles(RoleType.Admin)` instead, bound
once at module load or as a router-level `dependencies=` — a `user` must never
reach an admin mutation. *Write* means it touches the database: a POST that only
encodes or decodes its own body takes no `db` and is not one.

A short, closed set of endpoints is deliberately role-ungated, and nothing should
join it without argument. `/auth/register` and `/auth/login` are public — both
write, which is why they are named here rather than left to the rule above.
`/auth/refresh` and `PUT /users/settings` take bare `get_current_user`, so a guest
keeps its sliding session and its own theme; the settings service drops
`spoiler_level` for a restricted user rather than the endpoint refusing the call.

**A read whose rows are scoped to the caller gates like a write by default**, and
the test is what an empty answer would mean. Usually it reads as a bug rather
than as a permission boundary, which is the failure the gate exists to prevent —
that is why ratings, watchlist and spoiler visibility all 403 a guest instead of
returning nothing. Leave one ungated only where emptiness is the *intended*
state and the UI says so: the bell reads `/jobs/mine` for a guest who can never
own a job, and the navbar comments that it is deliberately always empty.

The admin/non-admin split is not the whole picture: the
[cron-authed schedulers](#triggering-operational-jobs) sit under `/admin` on a
separate chain with no role check at all. Every other
`/admin` sub-router binds its dependency once on the router; theirs binds
per-route, and neither it nor the parent carries one. So an endpoint added to
that module with a plain `@router.post(...)` is **unauthenticated**, not
admin-gated and not even bearer-gated — the decorator has to carry its own
`dependencies=`.

Compare with the `RoleType` enum, never a `.value` string — `.value` belongs
only at a serialization boundary, such as a JWT claim or a log line.

## The admin panel shows aggregates

Nothing an admin endpoint returns names one user's own figures — counts, rates, metrics
or the names they chose (a list, say). A breakdown is over every user: a total, a pooled
figure, a spread across users, a count of users past a line. The exception is a username
kept for auditing — who requested a job, marked an anime, created or redeemed a token. A
stored summary the panel reads holds to the same rule, with one more exception: a job that
failed for a user names them by uuid, never by name, beside the error, so its page can be
debugged without the backend log.

What it protects is a user's own data, such as their ratings, notes, watchlist entries and the
names they chose. A figure about how the app behaves for its users, such as how the recommender's
row changed or how often a pick came from it, may be reported over a group of any size, since
it reveals none of those.

## Triggering operational jobs

Sweeps, backups and scrapes run through the **running backend API**, never a
script that imports and calls a dispatcher directly. A direct call skips the real
path — uvicorn/HTTP, the cron and admin endpoints, and the `job_worker` loop with
its maintenance-flag bracketing — so it validates something the deployed app
never does.

Boot `uvicorn app.main:app` from `phsar/`, with the dev environment from
`README.md` active, and wait for `/health`. The cron-authed schedulers take
`Authorization: Bearer $JOBS_CRON_TOKEN`;
polling `GET /admin/jobs/detail` is on the **JWT admin** chain instead, so reuse
of the cron bearer there returns 401.
