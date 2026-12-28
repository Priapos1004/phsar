---
name: curation
description: Work through the deployed app's curation queues — read the pending merge, split and delete candidates, judge each against the rubric with web research on the deletes, agree one table of decisions with the user, then apply them through the admin API. Use when the user pastes curation candidates, asks what to merge, split or delete, or has added a season or year to the catalogue.
---

# Clear the curation queues

The queues, their lifecycle and what a delete destroys are in
[curation](../../../docs/features/curation.md); how a merge or split is detected is in
[relations](../../../docs/features/relations.md). What decides each candidate is
[rubric.md](rubric.md).

Run the script from the repo root with `.venv/bin/python`. It logs in with the admin
credentials in `phsar/.env`.

## Steps

1. **Get the deployed API's base URL** — from memory or the user. It is never written into
   the repo ([workflow.md](../../rules/workflow.md), "Never commit the deployed URL").
2. **Fetch** into a scratch directory of this pass's own; each fetch opens a `round-<n>` in it:
   `.venv/bin/python .claude/skills/curation/curation.py fetch --api <url> --out <dir>`.
   It only reads, and it refuses while a job is unfinished.
   - **After a season was added,** ask the user to re-run detection on the delete card
     ([why](../../../docs/features/curation.md#the-delete-queue)) once its scrapes have ended,
     which a fetch that isn't refused shows, then fetch again.
   - **If nothing is pending,** say so and stop on the first fetch; on a later one go to step 7.
   - A pasted queue names the same candidates; the fetched one also has their entries, ratings
     and native titles.
3. **Judge** every candidate in `queue.md` against [rubric.md](rubric.md). Deletes need web
   research:
   - **A few** (up to about 20): search yourself, several titles per turn.
   - **A bulk:** subagents in parallel, about 30 titles each, sliced by country because the
     sources differ. Each gets the paths to `queue.md` and the rubric, the keys it covers (it
     reads those sections alone, and greps the rest for its titles), and the report format: one
     line per title with its evidence and a verdict, then the titles whose evidence is weak.
     They never call the API, and nothing about the user or the project goes into a query.
4. **Agree.** Open with every **merge to split**
   ([rubric](rubric.md#first-is-it-a-merge-to-split)), however clear it looks. Name the
   entries that should leave, so one answer covers both halves. If there is none, say that.

   Then one table per queue, in the queue's order and under the titles the admin page shows:
   candidate, decision, reason in a few words. List apart from it:
   - the **unclear** ones, with your recommendation;
   - the **blocks**.

   Then ask once, naming what would be merged, split, deleted, blocked and dismissed. Change
   nothing before the answer.
5. **Apply.** Write the agreed decisions by key to `decisions.json` in that round's directory, as
   `{"M1": "merge", "S1": "dismiss", "D1": "delete", "D2": "block", "D3": "keep"}`, leave out
   whatever the user wants to decide themselves, and run
   `.venv/bin/python .claude/skills/curation/curation.py apply --api <url> --out <dir>`.
   Before the pass's first merge, split or delete it takes a backup. It skips a merge, split or
   delete whose candidate changed since the fetch and stops at the first error. Running it again
   carries on, except after a timeout or a 5xx: that call may have gone through, so fetch again
   and check.

   It refuses to delete anything rated or watchlisted. The user makes that delete in the app,
   which takes no backup, so only once `apply` has taken the pass's own; if nothing else in the
   pass needs one, ask them to create it on the admin page first.
6. **Go again from step 2** until only what the user kept for themselves is pending. A split the
   user agreed to as part of a merge to split goes ahead when exactly the entries named in the
   table would leave. Any other new candidate goes through step 4.
   - **A merge skipped as "no longer pending"** lost one side to an earlier merge. Ask the user to
     re-run detection on the merge card before the next fetch
     ([why](../../../docs/features/relations.md#merge-detection)).
   - **A candidate skipped twice for the same reason** leaves the loop: report it with the app's
     message.
7. **Finish** with the same command's `finish --api <url> --out <dir>`, which backs up the
   result. Then **report** what was merged, split, deleted, blocked, kept and skipped, how each
   merge to split ended, and both backups' filenames. If the user settled a kind of case the
   rubric doesn't cover, add the pattern there, not the single decision, and run `/ship-block`
   over it.
