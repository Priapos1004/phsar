---
description: Workflow-authoring invariants — triggers, pinning, credentials, event values in scripts, permissions and schedules — for any file under .github.
paths: ".github/**"
---

# CI rules

Root `CLAUDE.md` "## CI" lists the workflows and what each checks; this is what every
workflow has to keep.

## Scoped on push, whole on pull request

A workflow that gates a pull request filters `push:` by `paths:` to the part of the repo
it checks, and leaves `pull_request:` unfiltered. A skipped job never reports a status,
and a required check that never reports blocks the merge indefinitely. Only a check
nothing requires may filter its pull request side too.

A push to a branch that already has a PR therefore runs both. The `concurrency` group
(`${{ github.workflow }}-${{ github.ref }}`) cancels superseded runs *within* an event,
but push and `pull_request` carry different `github.ref` values and so never collapse
into each other: that overlap is the price of pre-PR feedback. Cancelling is off on
`main`, where it would leave the branch the README badges track on a cancelled status.

A workflow that saves Actions caches also names `branches: ['**']` under `push:`, to stay
off tags. GitHub ignores `paths:` on a tag push, and no other ref can restore a cache saved
on a tag, so each one only crowds out those `main` and open branches use.

## Pinned by commit

Every `uses:` names a full commit SHA, with its version as a comment
(`actions/checkout@<full sha> # vX.Y.Z`): a tag can be moved to other code, a commit
cannot. A tool a step runs from an image (OSV-Scanner) is pinned by digest for the same
reason; a base image read for what it ships floats, as the Dockerfiles' bases do.
Dependabot moves the action pins (`.github/dependabot.yml` says how, and why only those).

Every checkout sets `persist-credentials: false`: no job runs `git push`, so none needs
the token left on disk.

## Event values reach a script through `env:`

A tag, a branch name, a dispatch input or any other value from the event goes into a
`run:` script through the step's `env:`, never as `${{ }}` inside the script: the
expression is pasted in before the shell parses it, so a crafted value runs as code.
Check its shape before using it, as `build-images.yml` does with the tag. Outputs of a
step the workflow runs itself (`steps.python.outputs.python-path`) are not event values.

## Permissions

The workflow-level `permissions:` is `contents: read` unless every job needs more; a job
that needs more widens it for itself alone. Without the block a workflow gets the
repository's default token, which may write.

## Schedules

A `cron` runs off the hour: GitHub delays a run scheduled at minute 0, and under load
drops it, with no failure to show for it. GitHub also stops every scheduled workflow in a
public repository after 60 days without activity, and fails nothing when it does.
