---
name: ship-block
description: Run the pre-commit review pipeline on the current block of work, then present a commit plan for approval. Use before every commit; review-gate.sh blocks commits without it.
argument-hint: [optional note about the block being shipped]
---

# Ship a block of work

Runs the full review pipeline over everything uncommitted, then stops for approval.
Never commits on its own — the user approves every commit.

Every finding a step below raises is fixed, skipped with a stated reason, or put to the
user first as [workflow.md](../../rules/workflow.md) says. The exception is the one-line entries the behaviour reviewer lists below its cut-off: read
them, and act on one only if it shows a real bug.

## 0. Scope the block

```!
git status --short
git diff --stat
git diff --cached --stat
```

Classify the change set — it decides which steps below apply:

- **Frontend files touched** (`phsar/frontend/**`) → step 1 applies.
- **Prose-only** — every path ends `.md` **and** no file was added, renamed or
  deleted → skip step 3. Running `/update-docs` to commit a docs fix is circular.
  Adding or removing a file is *not* prose-only whatever its extension: it changes
  the tree and what other docs must point at.
- **Anything else** → all steps.

## 1. Frontend work stops for a human first

If frontend files changed, the user's visual verdict must **already be in** (see
"Ask first" in [workflow.md](../../rules/workflow.md)). This step is the second catch,
not the rule.

If it has not happened yet, **stop here** and say: *"Ready for your visual review —
here's what to check: …"*, listing the affected routes/components.

`/simplify` judges design quality, not whether the page is right: spacing, contrast,
alignment, broken hrefs, and ignored user settings are invisible to it. Backend-only
work skips this step because pytest covers correctness; UI has no such net.

Resume at step 2 once the user has looked.

## 2. Review the code

Lint opens every round. It takes well under a minute, and a reviewer reading code that
fails it reports what lint would have. The frontend line shares nothing with the
others, so run it as its own call in the same message.

```
(cd phsar && ruff check .)
(cd phsar && python -m tests.test_readme_schema)   # rewrites README's database diagram from the models
(cd phsar && pytest -m nodb -q -o log_cli=false)   # builds no database
(cd phsar/frontend && bun run check && bun run test)   # only when frontend files changed
```

`ruff check . --fix` takes the mechanical ones. A check of a doc that step 3 owns (the
endpoint table in `USER_FLOWS.md`, on a renamed route) may fail here: leave it for step
3, or fix it here on a prose-only block. The rest of `pytest` needs a running database
container, so it is not here.

Then invoke the **`simplify` skill**. It reviews **documentation prose as well as
code**.

**Never skip it on diff size.** A "tiny additive change" gets the same pass — the
review exists to catch what looks obvious to whoever wrote it.

In the same message as `/simplify`'s agents, launch one `Explore` agent told to read
`.claude/agents/functional-suitability-reviewer.md` and apply it — behaviour: what the
change gets wrong.

**Pass a rubric by path — never summarise it in the prompt.** Launch its agent on the
model the rubric's frontmatter names, and never name the rubric as a `subagent_type`
(see [authoring-rules.md](../../rules/authoring-rules.md)). Give each agent the diff
path, the repo root, and one sentence on what the change does. Nothing else. The diff
covers everything uncommitted, untracked files included; regenerate it before every
launch:

```
(cd "$(git rev-parse --show-toplevel)" && { git diff HEAD; git ls-files --others --exclude-standard -z | xargs -0 -n1 git diff --no-index /dev/null; true; }) | grep -v '^[-+ ] *--hash=' > <diff path>
```

Docs wait until this step settles, because review fixes routinely change what they
would describe.

## 3. Update the docs

Invoke the **`update-docs` skill** via the Skill tool. It owns the target list — do not
hand-edit docs instead, because it reaches targets a manual CLAUDE.md edit reliably
misses (the `phsar/README.md` folder tree above all).

## 4. Review the prose

`/simplify` weights prose against code-quality angles, so redundancy and decay
survive it, and the prose step 3 wrote has had no review yet. Launch **one `Explore`
agent per rubric below, in parallel** (one message, one Agent call each), passed as in
step 2:

- `.claude/agents/docs-ownership-reviewer.md` — cross-file: who already owns the fact.
- `.claude/agents/docs-decay-reviewer.md` — in-diff: what will rot unattended.

Their scope covers docstrings and code comments as well as `.md`, which is why this
step lives here and not in `/update-docs`.

## 5. Lint again

Run step 2's lint in full, with nothing left for a later step: a fix too small to start
another round still has to pass it.

## 6. Stamp the review marker

```
cd "$(git rev-parse --show-toplevel)" && .claude/hooks/mark-reviewed.sh
```

The `cd` is load-bearing, not decoration. The Bash tool's working directory
persists between calls, so a bare `cd phsar` in an earlier step leaves this
resolving to `phsar/.claude/hooks/…` — and the failure is a stamp that never
happens, so the next `git commit` is denied for work that *was* reviewed. The
lint commands above use subshells for the same reason. `$CLAUDE_PROJECT_DIR` is
not the escape hatch: it is set for hooks, not for tool calls, and expands empty
here.

Last, after every edit above. The marker records the **content hash** of every
changed file, and `review-gate.sh` refuses a commit whose staged content isn't in it —
so stamping earlier would vouch for work done afterwards.

## 7. Present the commit plan and stop

Propose commits as **logical blocks**, with the message for each — see "Commit blocks"
and "Commit messages" in [.claude/rules/workflow.md](../../rules/workflow.md). The run's
last commit carries its counts as a trailer on the line directly above the attribution,
with no blank line between, or git won't read it as one:
`Review-rounds: code N, comment re-checks N, prose N, visual N`. That is step 2's rounds,
the behaviour reviewer's re-checks of a comment, step 4's passes and the visual verdicts.
State step 5's lint result. Then **stop and wait** — the user approves before anything is
committed.

## Re-entrancy

A fix made during this pipeline is new, unreviewed work: never bundle reviewed-A with
fresh-B into one commit. A finding the behaviour reviewer rated LOW or below, fixed as its
**Fix** proposes and only in comments, docstrings or existing docs, goes back nowhere: the
reviewer checked that wording against the code when it proposed it. Where any other fix
sends the block back depends on what it changes, and a fix matching two goes to the earlier
step. It goes back only to a step already passed; otherwise the pipeline goes on in order.

- **Code, beyond a mechanical auto-fix** → step 1 if it changes what a page shows,
  else step 2. A refactor that means to keep behaviour counts: that intent is what
  review checks.
- **A comment or docstring that adds, alters or narrows a claim, with no code changed** →
  the behaviour reviewer alone, on the whole block, launched the way step 2 launches it but
  with no lint (step 5 lints); then on from the step after the one the fix was made in,
  and from step 5 at the latest. It is the one reviewer that checks every claim against
  the code. One that only deletes a claim, or rewords it, goes back nowhere.
- **Adds, renames or deletes a file** → step 3, which owns the README tree.
- **Other prose beyond wording, outside comments and docstrings** → step 4.

Every round reviews the whole block: a fix can break what an earlier round passed.

$ARGUMENTS
