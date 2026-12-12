---
description: Test-authoring invariants — what makes a test a guard, and what the test environment (the dev database under PHSAR_TEST_DB=dev, jsdom, process-wide state) can't be trusted to show.
paths: "phsar/{tests,frontend/src/tests}/**/*"
---

# Writing a test

How to **run** the suites is in root `CLAUDE.md`.

## A new test is not a guard until it has been seen to fail

Break the code it covers, confirm the test fails, revert. A green run cannot
tell a real guard from a vacuous one, so the sabotage **is** the verification.

A tiebreak or precedence assertion is only a guard when every *other* mechanism
in the code under test points the opposite way. Otherwise it passes for a reason
unrelated to what it claims: the fixture happens to agree with the fallback, and
the test survives deleting the rule it was written for.

Where a test genuinely cannot separate two implementations, **say so** rather
than leaving it looking like coverage.

**A selector that finds nothing whether the code works or not is not a check.**
Svelte omits an attribute whose value is `null`, so `querySelector('[data-x]')`
returns null both when the element is absent and when it rendered unmarked.
Assert the element — a class or a role — and read the attribute off that.

**A click on a `disabled` button proves nothing.** jsdom still dispatches it, and
Svelte's delegated listener runs the handler when the button is the target, so
"nothing happened" passes only on the handler's own guard. Assert `toBeDisabled()`
on the element instead.

## A module that never reaches the database is marked `nodb`

`pytestmark = pytest.mark.nodb`, so `/ship-block` runs it before every commit. A wrong
mark fails that run (root `CLAUDE.md`'s Test Config says why), unless the module reaches
the database outside SQLAlchemy, through a subprocess such as `pg_dump`.

## Where the invariant is "this path is never taken", assert on the path

Spy the call that must not happen, rather than the output it would have produced.

`TZ` is the standing case: Node reads it **once at startup**, so a per-test
reassignment changes nothing and the loop that looks like a matrix runs one
zone. `rules/frontend.md` carries the date-formatter instance and its guard.

## A fixture in a database-wide list must outrank what the database holds

Under `PHSAR_TEST_DB=dev` the suite runs on the dev database's rows, so a fixture asserted
in a capped, database-wide list passes on its own empty database and drops out on the dev
one. Give it a `created_at` ahead of now, and apart from each other fixture's: one
transaction shares `now()`.

## Anything that outlives its call needs teardown

Cancel the frame, clear the timer, unsubscribe — from `afterEach`, or through a
disposer the test calls. A `requestAnimationFrame` loop still scheduling past the
end of its test fires into the **next** one, against a detached node and the
shared spy.

**Its symptom is never the test that caused it** — a neighbouring test fails,
usually with an inflated call count. Look at what the previous test started.

## jsdom has no layout, paint or scrolling

So an assertion about *when* something lands is a timer assertion wearing a paint
assertion's clothes. Split the arithmetic into a pure function, keep the DOM half
thin, and state which half is actually covered. Where the real check is a human
looking at the page, `rules/frontend.md` governs the handoff.

Media queries answer a fixed 1024×768 screen, so a component that reads the width
(`MediaQuery`) renders as it would at 1024px. A test wanting another width stubs
`matchMedia` itself; setting `innerWidth` changes no query.

## A cross-file invariant needs an importable form

Two files that must agree, with a comment on each saying they do, are checked by
nothing. Export the shared fact from one owner, have the other derive from it,
and walk it in a test.

A constant in a component's **instance** `<script>` is unreachable from a test —
only a `<script module>` block can export — so a fact a component must share
belongs in the util that owns it, not in the component.

Across the language boundary the backend test reads the frontend file itself — and
that file then needs a line in `backend-test.yml`'s push `paths`, or a push
touching only it never runs the check.

**A DTO builder two frontend suites need is a shared fact too.** It lives in
`phsar/frontend/src/tests/fixtures/` and returns its type without an `as` cast, so a
field the DTO gains fails the type check in that one place instead of going missing
from a copy in each suite.
