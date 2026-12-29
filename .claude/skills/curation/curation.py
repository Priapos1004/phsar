"""The curation pass's API steps against the deployed backend (SKILL.md runs them).

One directory holds one pass, and each `fetch` opens a round in it: the pending queues,
and `queue.md`, the review's input, with every candidate under a key (M1, S1, D1 …, in the
admin page's order) and what it holds, then the earlier merge and split dismissals about
their anime. `apply` carries out the latest round's `decisions.json`; keeping it beside its
queue is what stops a key from meaning another candidate after the next fetch. `finish`
closes the pass.
"""

import argparse
import json
import sys
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from dotenv import dotenv_values

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "galaxy-names"))
from galaxy_names import ENV, login

QUEUES = {"M": "merge", "S": "split", "D": "delete"}
VERBS = {"M": {"merge", "dismiss"}, "S": {"split", "dismiss"}, "D": {"delete", "block", "keep"}}
# The only answers an admin can take back in the app, so the only ones that need no backup.
REVERSIBLE = {"dismiss", "keep"}
ACTIVE = ("queued", "running")
# Longer than a season's scrapes take, so no sweep with scrapes left falls outside it.
SWEEP_LOOKBACK = timedelta(days=14)
# Both stay well inside a login's life (ACCESS_TOKEN_EXPIRE_MINUTES), which nothing here extends.
BACKUP_TIMEOUT_S = 300
LOGIN_AGE_S = 300


class Skip(Exception):
    """This candidate can't be carried out as agreed; the rest of the run can."""


def get(client: httpx.Client, path: str, **params):
    return client.get(path, params=params).raise_for_status().json()


def anime(client: httpx.Client, uuid: str) -> dict:
    return get(client, "/media/anime", anime_uuid=uuid)


def with_mal_url(client: httpx.Client, uuid: str) -> dict:
    """An anime plus its main entry's MAL page."""
    detail = anime(client, uuid)
    lead = next((m for m in detail["media"] if m["relation_type"] == "main"), detail["media"][0])
    return detail | {"mal_url": get(client, "/media", media_uuid=lead["uuid"])["mal_url"]}


def pending(client: httpx.Client, kind: str) -> list[dict]:
    return get(client, f"/admin/{kind}-candidates")


def gather[T](read: Callable[[str], T], keys: Iterable[str]) -> dict[str, T]:
    keys = list(keys)
    with ThreadPoolExecutor(4) as pool:
        return dict(zip(keys, pool.map(read, keys), strict=True))


def entries(detail: dict) -> list[str]:
    return sorted(media["uuid"] for media in detail["media"])


def unfinished_jobs(client: httpx.Client) -> set[str]:
    def kinds(**params) -> set[str]:
        return {job["kind"] for status in ACTIVE for job in get(client, "/admin/jobs", status=status, **params)["items"]}

    # The list hides a season's scrapes, which run on long after the sweep that queued them.
    since = (datetime.now(UTC) - SWEEP_LOOKBACK).isoformat()
    sweeps = [job["uuid"] for kind in ("seasonal_sweep", "upcoming_sweep")
              for job in get(client, "/admin/jobs", kind=kind, created_after=since, limit=500)["items"]]
    return kinds().union(*gather(lambda uuid: kinds(parent_uuid=uuid, limit=1), sweeps).values())


def connect(api: str) -> httpx.Client:
    """Log in, and stop while a job is unfinished, since one can change the catalogue or the queues."""
    try:
        client = login(api)
    except httpx.HTTPStatusError as error:
        if error.response.status_code == 503 and '"maintenance":true' in error.response.text.replace(" ", ""):
            sys.exit("STOPPED: the app is in maintenance, as it is while a sweep runs. Try again once it ends.")
        raise
    if kinds := unfinished_jobs(client):
        sys.exit(f"STOPPED: unfinished jobs ({', '.join(sorted(kinds))}). Try again once they end.")
    return client


def latest_round(pass_dir: Path) -> Path | None:
    return max(pass_dir.glob("round-*"), key=lambda path: int(path.name.removeprefix("round-")), default=None)


def named(row: dict) -> str:
    """The English title, which the admin page shows by default, then MAL's own."""
    english = row.get("name_eng")
    return f"{english} [{row['title']}]" if english and english != row["title"] else row["title"]


def subject(row: dict) -> str:
    """What a candidate is about, whichever queue it is in."""
    if "anime_a" in row:
        return f"{named(row['anime_a'])} ← {named(row['anime_b'])}"
    return named(row.get("source_anime") or row)


def listed(media: Iterable[dict]) -> list[str]:
    return [f"- {named(m)} ({m['media_type']}, {m['anime_season_year'] or '–'}, {m['relation_type']})" for m in media]


def following_split(row: dict) -> list[str]:
    """The split a merge into the listed A, the side `apply` keeps, would raise."""
    if "following_split" not in row:
        # A backend older than v0.16.9; remove once production runs that.
        return ["Split after the merge: unknown, this backend doesn't send it. Work it out from "
                "docs/features/relations.md, Pass 3"]
    split, kept = row["following_split"], row["anime_a"]["uuid"]
    if split is None:
        return ["Split after the merge: none"]
    if kept not in split["raised_if_kept"]:
        return ["Split after the merge: none new, the kept side already has this one, pending or decided"]
    return ["Split after the merge, one line per new anime:"] + [
        "- " + "; ".join(f"{named(m)} ({'kept' if m['anime_uuid'] == kept else 'merged in'})" for m in cluster)
        for cluster in split["clusters"]
    ]


def merge_section(row: dict, details: dict[str, dict]) -> list[str]:
    lines = [f"{row['detected_by']}, {row['similarity_score']:.0%}"]
    for label, side in (("Kept", row["anime_a"]), ("Merged in", row["anime_b"])):
        detail = details[side["uuid"]]
        lines += ["", f"{label}: {side['media_count']} entries, {side['rating_count']} ratings, {detail['mal_url']}",
                  *listed(detail["media"])]
    changes = [f"{named(c)}: {c['old_relation_type']} → {c['new_relation_type']}" for c in row["pending_reclassifications"]]
    return [*lines, "", "Relabelled by the merge: " + ("; ".join(changes) or "none"), *following_split(row)]


def split_section(row: dict, details: dict[str, dict]) -> list[str]:
    detail = details[row["source_anime"]["uuid"]]
    staying, lines = detail["media"], [detail["mal_url"], ""]
    for cluster in row["clusters"]:
        leaving = {member["media_uuid"] for member in cluster["members"]}
        lines += [f"Would become its own anime, anchored on {cluster['suggested_anchor_mal_id']}:",
                  *listed(m for m in staying if m["uuid"] in leaving),
                  "MAL's links to the rest: " + (", ".join(sorted({edge[2] for edge in cluster["bridge_edges"]})) or "none"), ""]
        staying = [m for m in staying if m["uuid"] not in leaving]
    return [*lines, "Would stay:", *listed(staying)]


def delete_section(row: dict, details: dict[str, dict]) -> list[str]:
    # None on a `sweep_404` row.
    votes = "" if row["scored_by"] is None else f"{row['scored_by']} votes, "
    lines = [f"{row['detected_by']}, {votes}{row['rating_count']} ratings, {row['watchlist_count']} watchlist entries, "
             f"https://myanimelist.net/anime/{row['mal_id']}"]
    if row["anime_media_count"] > 1:
        lines.append(f"One of {row['anime_media_count']} entries in {row['anime_title']}")
    # A candidate whose media is already gone keeps its row, with nothing left to read.
    if media := details.get(row["media_uuid"]):
        length = f"{media['duration_seconds'] / 60:.0f} min" if media["duration_seconds"] else "length unknown"
        lines += [f"Native title: {media['name_jap'] or '–'}",
                  f"{media['media_type']}, {media['episodes'] or '?'} × {length}, {media['aired_from'] or media['anime_season_year'] or 'undated'}"
                  f" · studio: {', '.join(media['studio']) or '–'} · source: {media['original_source'] or '–'}"
                  f" · genres: {', '.join(media['genres']) or '–'}",
                  (media["description"] or "No description.")[:400].replace("\n", " ")]
    return lines


def dismissed_section(client: httpx.Client, details: dict[str, dict], media: dict[str, dict]) -> list[str]:
    """The earlier merge and split dismissals about the anime under review.

    A kept delete is left out: it decides no merge or split.
    """
    reviewed = details.keys() | {m["anime_uuid"] for m in media.values()}
    past = gather(lambda kind: get(client, f"/admin/{kind}-candidates/dismissed"), ("merge", "split"))
    merges = [row for row in past["merge"] if reviewed & {row["anime_a"]["uuid"], row["anime_b"]["uuid"]}]
    splits = [row for row in past["split"] if row["source_anime"]["uuid"] in reviewed]
    lines = [f"## Dismissed earlier, about these anime ({len(merges) + len(splits)})", ""]
    # `↔`, since only a pending pair comes with the side to keep first.
    lines += [f"- Merge: {named(row['anime_a'])} ↔ {named(row['anime_b'])}, {row['detected_by']}, dismissed {row['dismissed_at'][:10]}"
              for row in merges]
    for row in splits:
        lines.append(f"- Split: {subject(row)}, dismissed {row['dismissed_at'][:10]}. Would become their own anime:")
        lines += ["  - " + ("; ".join(map(named, cluster["members"])) or "no entry that is still here") for cluster in row["clusters"]]
    # The anime a dismissal is about, unless a candidate's own section lists its entries.
    about = [row[side] for row in merges for side in ("anime_a", "anime_b")] + [row["source_anime"] for row in splits]
    others = {side["uuid"] for side in about} - details.keys()
    for other in gather(lambda uuid: with_mal_url(client, uuid), others).values():
        lines += ["", f"### {named(other)}", "", other["mal_url"], *listed(other["media"])]
    return lines


def fetch(args: argparse.Namespace) -> None:
    client = connect(args.api)
    queues = {letter: pending(client, kind) for letter, kind in QUEUES.items()}
    merging = {side["uuid"] for row in queues["M"] for side in (row["anime_a"], row["anime_b"])}

    details = gather(lambda uuid: with_mal_url(client, uuid), merging | {row["source_anime"]["uuid"] for row in queues["S"]})
    media = gather(lambda uuid: get(client, "/media", media_uuid=uuid), [row["media_uuid"] for row in queues["D"] if row["media_uuid"]])
    rows: dict[str, dict] = {}
    lines: list[str] = []
    # `apply` works in this order too, since a merge can take a delete candidate into a franchise.
    for letter, section, source in (("M", merge_section, details), ("S", split_section, details), ("D", delete_section, media)):
        lines += [f"## {QUEUES[letter].capitalize()} candidates ({len(queues[letter])})", ""]
        for n, row in enumerate(queues[letter], 1):
            rows[f"{letter}{n}"] = row
            lines += [f"### {letter}{n} — {subject(row)}", "", *section(row, source), ""]
    print(" · ".join(f"{len(queues[letter])} {kind}" for letter, kind in QUEUES.items()), "pending")
    if not rows:
        return
    lines += dismissed_section(client, details, media)
    last = latest_round(args.out)
    here = args.out / f"round-{int(last.name.removeprefix('round-')) + 1 if last else 1}"
    here.mkdir(parents=True)
    (here / "queue.json").write_text(json.dumps(
        {"rows": rows, "held": {uuid: entries(details[uuid]) for uuid in merging}, "done": []}))
    (here / "queue.md").write_text("\n".join(lines))
    print(f"review input: {here / 'queue.md'}")


def check_decisions(decisions: dict[str, str], rows: dict[str, dict]) -> None:
    problems = []
    for key, verb in decisions.items():
        if key not in rows:
            problems.append(f"{key}: not in queue.json")
        elif verb not in VERBS[key[0]]:
            problems.append(f"{key}: '{verb}' is not one of {', '.join(sorted(VERBS[key[0]]))}")
        # The app's own dialog shows what a delete destroys, so one that costs user data is made there.
        elif verb in ("delete", "block") and (rows[key]["rating_count"] or rows[key]["watchlist_count"]):
            problems.append(f"{key}: has ratings or watchlist entries, so delete it in the app")
    if problems:
        sys.exit("Nothing was changed:\n" + "\n".join(problems))


def back_up(client: httpx.Client, label: str) -> str:
    job = client.post("/admin/backups", json={"label": label}).raise_for_status().json()["job_uuid"]
    deadline = time.monotonic() + BACKUP_TIMEOUT_S
    while (state := get(client, "/admin/jobs/detail", job_uuid=job))["status"] in ACTIVE:
        if time.monotonic() > deadline:
            sys.exit("STOPPED: the backup did not finish in time")
        time.sleep(3)
    summary = state["result_summary"] or {}
    if state["status"] != "succeeded" or summary.get("integrity") != "ok":
        sys.exit(f"STOPPED: the backup {state['status']}, integrity {summary.get('integrity')}")
    print(f"{label} backup: {summary['filename']}")
    return summary["filename"]


def act(client: httpx.Client, kind: str, verb: str, uuid: str, body: dict | None = None) -> None:
    try:
        answer = client.post(f"/admin/{kind}-candidates/{verb}", params={"uuid": uuid}, json=body)
    except httpx.TransportError as error:
        sys.exit(f"STOPPED: no answer to {kind} {verb} ({error}). It may have gone through, so fetch again.")
    # The app refused this candidate and changed nothing, so the rest of the run can go on.
    if answer.status_code in (404, 409):
        raise Skip(answer.json()["detail"])
    if answer.is_error:
        sys.exit(f"STOPPED: {kind} {verb} answered {answer.status_code}: {answer.text[:300]}")


def leaving(row: dict) -> list[list[str]]:
    return [sorted(member["media_uuid"] for member in cluster["members"]) for cluster in row["clusters"]]


def carry_out(client: httpx.Client, kind: str, verb: str, row: dict, held: dict[str, list[str]]) -> str:
    if verb in REVERSIBLE:
        act(client, kind, "dismiss", row["uuid"])
        return verb
    live = next((r for r in pending(client, kind) if r["uuid"] == row["uuid"]), None)
    if live is None:
        raise Skip("no longer pending")
    if verb == "merge":
        kept, gone = row["anime_a"]["uuid"], row["anime_b"]["uuid"]
        if gather(lambda uuid: entries(anime(client, uuid)), (kept, gone)) != {uuid: held[uuid] for uuid in (kept, gone)}:
            raise Skip("its entries changed since the fetch")
        # Always the listed A, which the app orders as its recommended keep.
        act(client, kind, "merge", row["uuid"], {"keep_uuid": kept})
        # A later merge into the same anime expects both sides' entries there.
        held[kept] = sorted(held[kept] + held.pop(gone))
        return f"merged, {len(held[kept])} entries"
    if verb == "split":
        # Only who leaves: a merge earlier in the run can relabel them without moving any.
        if leaving(live) != leaving(row):
            raise Skip("its entries changed since the fetch")
        act(client, kind, "split", row["uuid"])
        return "split"
    if live["rating_count"] or live["watchlist_count"]:
        raise Skip("rated or watchlisted since the fetch")
    if row["anime_media_count"] == 1 and live["anime_media_count"] > 1:
        raise Skip("joined a franchise since the fetch")
    act(client, kind, "remove", row["uuid"], {"confirm": dotenv_values(ENV)["ADMIN_USERNAME"], "blacklist": verb == "block"})
    return "deleted and blocked" if verb == "block" else "deleted"


def apply(args: argparse.Namespace) -> None:
    here = latest_round(args.out)
    if here is None or not (here / "decisions.json").exists():
        sys.exit(f"Nothing was changed: no decisions.json in {here or args.out}")
    saved = json.loads((here / "queue.json").read_text())
    decisions: dict[str, str] = json.loads((here / "decisions.json").read_text())
    check_decisions(decisions, saved["rows"])
    # What a run that stopped had done is passed over, so running it again carries on.
    todo = [key for key in saved["rows"] if key in decisions and key not in saved["done"]]
    client, since = connect(args.api), time.monotonic()
    opening = args.out / "pre-curation.txt"
    if any(decisions[key] not in REVERSIBLE for key in todo):
        if opening.exists():
            print(f"covered by this pass's {opening.read_text()}")
        else:
            opening.write_text(back_up(client, "pre-curation"))
    for key in todo:
        if time.monotonic() - since > LOGIN_AGE_S:
            client, since = connect(args.api), time.monotonic()
        row = saved["rows"][key]
        try:
            outcome = carry_out(client, QUEUES[key[0]], decisions[key], row, saved["held"])
        except Skip as reason:
            outcome = f"SKIPPED, {reason}"
        saved["done"].append(key)
        (here / "queue.json").write_text(json.dumps(saved))
        print(f"{key}: {outcome} — {subject(row)}", flush=True)


def finish(args: argparse.Namespace) -> None:
    opening = args.out / "pre-curation.txt"
    if not opening.exists():
        print("no closing backup: this script merged, split or deleted nothing since the last one. "
              "If the user did in the app, ask them to create a backup on the admin page.")
        return
    back_up(connect(args.api), "post-curation")
    print(f"to undo the whole pass, restore {opening.read_text()}")
    # Closed: anything applied from this directory later is a new pass, with a backup of its own.
    opening.rename(args.out / "finished.txt")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=["fetch", "apply", "finish"])
    parser.add_argument("--api", required=True, help="the deployed backend's base URL")
    parser.add_argument("--out", required=True, type=Path, help="a scratch directory of this pass's own")
    args = parser.parse_args()
    {"fetch": fetch, "apply": apply, "finish": finish}[args.step](args)


if __name__ == "__main__":
    main()
