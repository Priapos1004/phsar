---
description: Modelling and migration invariants — BaseModel, operational sidecars, and the index rules autogenerate can silently undo.
paths: "phsar/{app/models,app/daos,alembic}/**/*.py"
---

# Database rules

## New tables inherit `BaseModel`

`id + uuid + created_at + modified_at` by default — including cache and sidecar
tables where `uuid` feels unnecessary. The timestamps are debugging signal: when a
row's behaviour diverges from what its content suggests, when it was inserted
versus last touched is sometimes the only evidence available, and consistency
across every table beats per-table justification.

The tables on bare `Base` are pure caches recomputed from other tables (`user_visible_media`,
`recommendations`), each arguing the case in its docstring. Treat that as the exception that
needs arguing, not the default — and if a new table has the same case, raise it rather than deciding
alone.

## A column is `Mapped[T] = mapped_column(...)`, and the annotation follows the DDL

Not the intent. A column without `nullable=False` is nullable, so its annotation takes
`| None` **even where the value is logically required** — `media_genre` and
`media_studio` hold FKs in exactly that state, and tightening them is a migration, not
an annotation fix.

Pass the Core type explicitly (`mapped_column(Float, nullable=True)`, never bare).
Given the type, SQLAlchemy never consults the annotation to build the column, so a
wrong annotation stays a typing bug instead of becoming a DDL one.

Relationships take `Mapped[list["X"]]` or `Mapped["X"]` / `Mapped["X | None"]` by
whether the FK is nullable — read it off the mapper rather than guessing. Targets
belong in a `TYPE_CHECKING` block unless the module is already imported at runtime.

A `@hybrid_property` and its SQL twin must not share a name — the second `def` reads
as a redefinition. Use `@X.inplace.expression` on a `_x_expression` classmethod, and
keep the SQL side an expression: `base_dao.get_min_max` and `filter_service` reach it
through `getattr(model, name)`.

## Newest-first ordering carries a tiebreak

Newest-first ordering always goes through `base_dao.recency_order(model)`, which
appends a primary-key tiebreak. Not optional polish — the timestamps tie by
construction, and the helper's docstring says how they tie and what breaks without
it. Pinned by `test_get_items_orders_tied_rows_by_id_desc`, whose docstring says why
it asserts the intended order rather than that repeated calls agree.

Search sorts are the exception; `search_filters.sort_order`'s docstring says why.

## Operational state goes in a 1:1 sidecar

When adding tracking or audit state — `last_checked_at`, sweep counters, freshness
pointers — to an entity that is serialized to the API, put it in a sidecar table
rather than a column on the canonical row.

Ask: is this **what the entity is**, or **how the system tracks it**? The latter is
a sidecar. Catalog rows reach Pydantic via `model_dump()`, so an inline tracking
column leaks sweep cadence into API responses and widens the row.

Shape: `unique=True` on the FK column to enforce 1:1 (as `anime_freshness` and
`media_freshness` do), plus `uselist=False` and `cascade="all, delete-orphan"` on
the parent relationship (which carries the codebase-wide loader setting from
[backend.md](backend.md) like every other). Read paths **`LEFT JOIN` and `COALESCE`**
against a sensible default (e.g. the parent's `created_at`) so a parent inserted
without its sidecar still queries correctly.

Inline columns stay right for fields the API legitimately exposes (`media.score`,
`media.airing_status`) and for the `BaseModel` timestamps.

## A bare calendar date is a `Date` column

A value the upstream publishes with no time of day is `Date` (`media.aired_from`
/ `aired_to`). `DateTime` has to invent a time and a zone, and the invented
midnight then reads as real precision to every consumer downstream.

Retyping one needs `USING (col AT TIME ZONE 'UTC')::date`, because a bare
`timestamptz::date` resolves through the session `TimeZone` and shifts every
value a day west of Greenwich.

## An age, a cadence or an order reads `Media.premiere_day`

Never `aired_from`: MAL gives some premieres only as a year, which leaves the date NULL, so a
query on it silently skips those media. When a media ended reads `FINISHED_ON` and `FINISHED_IN`
(`search_filters.py`), never `aired_to` alone, for the same reason.

## Indexes must be declared in the model, not only the migration

An index present in a migration but absent from the model's module-scope
`Index(...)` block will be **proposed for DROP by the next `--autogenerate`**, so a
migration-only index silently loses its query the access path it exists for.
`alembic check` is the guard, and only against a database the migration chain built —
`tests/test_migrations.py` runs it against the suite's.

**It is a partial guard.** Nullability, column types, indexes, FK constraints and native
enum labels fail loudly; `server_default`, Python-side `default` and `onupdate` are not compared at all,
so dropping one ships green. Review those by eye whenever column definitions move.

Do **not** index a sidecar's `last_checked_at`. The planner could not use it (the
staleness predicate is a `coalesce` across a joined table, so it isn't sargable,
and the `ORDER BY` sits on the nullable side of a LEFT JOIN), and it would be worse
than inert: it would be the only indexed *mutable* column on the sidecar, turning
every sweep write into a non-HOT update.

## A native enum's labels are maintained by hand

The Python enum and the Postgres type must hold the same labels. Adding a member is a
hand-written `ALTER TYPE … ADD VALUE` migration, which autogenerate never writes:
without it every write of the member fails, and a label the Python enum lacks makes
every read of its rows raise `LookupError`. A comparator in `alembic/env.py` makes
`alembic check` and `--autogenerate` raise while the labels differ, for an enum held in an
array too. It raises rather than writing the op because Alembic cannot reverse an
`ExecuteSQLOp` into a downgrade.

A downgrade that recreates the type to drop a label must drop and rebuild every partial
index whose predicate compares the column to a label (`jobs.kind` has them): the re-cast
fails on them otherwise.

A migration that relabels an enum maps the labels back in its downgrade. A cast to text
keeps the new labels, and the next upgrade's `CASE`, knowing only the old ones, NULLs
them. Prove it with upgrade → downgrade → upgrade on a restored dump, comparing counts.

`ADD VALUE` appends unless placed with `BEFORE`/`AFTER`, so a type's label order can
differ from its Python enum's — and `ORDER BY` on the column follows the type. Where the
order means something, sort by an explicit key.

An enum whose values are display labels (`OriginalSource`) persists them through
`values_callable` — the default persists member *names*. Dropping it trips that
comparator wherever a name differs from its value; `test_enum_columns_store_their_label`
pins the round-trip.

## A `case()` over an enum column takes the searched form

`case((col == member, value), …)`, never the `case(mapping, value=col)` shorthand: it
binds its keys untyped and asyncpg refuses the comparison. Compiling the statement
doesn't show it, only a real database does.

## A migration that creates a type or a table drops a leftover one first

`pg_restore --clean` only drops what the dump contains, so restoring a dump older than
the object leaves it orphaned, and a bare `CREATE` then fails the next boot's upgrade.

## Removing a landed migration downgrades every database at it first

Alembic cannot step back from a revision whose file is gone, so reverting or deleting a
commit that holds a migration strands any database stamped at it. Downgrade each one past
it while the file still exists.

## A trigger lives in its migration, and a test is its only guard

A trigger's function is written inside the migration that creates it, which makes the
migration its source: changing it is a new migration that replaces the function, never an edit
to a landed one. `alembic check` compares neither functions nor triggers, so a trigger dropped
or altered by hand ships green — the tests that write through it, against the database the
migration chain built, are what notices: the test module whose docstring opens with the
trigger's name.

**A trigger that writes child rows checks their parents still exist.** Deleting a user or a
media cascades through `watchlist`, and each cascaded row fires the trigger after its parent
is already gone; a row it then inserts fails its foreign key and with it the whole deletion.

## A migration docstring is frozen, so it may narrate

It is dated and read as a record of its moment, so `workflow.md`'s present-tense
rule does not reach it — and neither does the count rule: a row count in one is a
snapshot of the database that revision runs against, not a fact anyone must keep
true.

Say what it did to the rows and why that could not wait for the normal path to
converge them. Don't restate a standing value it happens to cite — a tunable's
default, a threshold — link to the doc that owns it: the frozen copy outlives the
rule it described and then contradicts it, and editing a landed migration is the
only repair.
