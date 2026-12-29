"""Tests for merge_candidate_service: list ordering + merge with keep_uuid.

Detection-side coverage lives in test_merge_detection.py. Router-level
coverage lives in tests/routers/test_admin.py. This file pins down the
service's recommended-A ordering and the merge service's keep_uuid swap.
"""

from datetime import date
from uuid import UUID

import pytest
from sqlalchemy import select

from app.daos.merge_candidate_dao import MergeCandidateDAO
from app.exceptions import (
    InvalidMergeKeepError,
    MergeCandidateNotFoundError,
)
from app.models.anime import Anime
from app.models.media import Media, MediaType, RelationType
from app.models.media_relation_edges import MediaRelationEdges
from app.models.media_studio import MediaStudio
from app.models.merge_candidate import MergeCandidate, MergeCandidateStatus
from app.models.ratings import Ratings
from app.models.split_candidate import SplitCandidate, SplitCandidateStatus
from app.models.studio import Studio
from app.models.users import RoleType, Users
from app.services.delete_candidate_service import detect_low_signal_candidates
from app.services.merge_candidate_service import (
    delete_decision,
    dismiss,
    list_dismissed,
    list_pending,
    merge,
)
from app.services.merge_detection_service import DETECTOR_RELATION_LINK
from tests._helpers import (
    low_signal_columns,
    media_kwargs,
    pending_merge,
    queued_for_deletion,
    split_cluster,
    standalone,
)


async def _make_pair(
    db_session,
    *,
    a_mal: int,
    b_mal: int,
    a_aired_from: date | None = None,
    b_aired_from: date | None = None,
) -> tuple[Anime, Anime, Media, Media, UUID]:
    studio = Studio(name=f"Service Studio {a_mal}")
    db_session.add(studio)
    await db_session.flush()

    a = Anime(mal_id=a_mal, title=f"Service A {a_mal}")
    b = Anime(mal_id=b_mal, title=f"Service B {b_mal}")
    db_session.add_all([a, b])
    await db_session.flush()

    media_a = Media(**media_kwargs(a.id, a_mal * 10, aired_from=a_aired_from))
    media_b = Media(**media_kwargs(b.id, b_mal * 10, aired_from=b_aired_from))
    db_session.add_all([media_a, media_b])
    await db_session.flush()

    db_session.add_all([
        MediaStudio(media_id=media_a.id, studio_id=studio.id),
        MediaStudio(media_id=media_b.id, studio_id=studio.id),
    ])
    await db_session.flush()

    a_id, b_id = sorted((a.id, b.id))
    candidate = MergeCandidate(
        anime_a_id=a_id, anime_b_id=b_id,
        similarity_score=0.95, detected_by="title_studio",
        status=MergeCandidateStatus.pending,
    )
    db_session.add(candidate)
    await db_session.flush()
    return a, b, media_a, media_b, candidate.uuid


@pytest.mark.asyncio
async def test_list_pending_orders_by_earliest_aired_from(db_session):
    """When both sides have aired_from, the side that aired earlier is
    surfaced as anime_a (the recommended-keep side)."""
    earlier = date(2010, 1, 1)
    later = date(2018, 1, 1)
    a, b, _, _, candidate_uuid = await _make_pair(
        db_session, a_mal=90101, b_mal=90102,
        a_aired_from=later, b_aired_from=earlier,
    )

    items = await list_pending(db_session)
    item = next(it for it in items if it.uuid == str(candidate_uuid))
    assert item.anime_a.uuid == str(b.uuid)
    assert item.anime_b.uuid == str(a.uuid)


@pytest.mark.asyncio
async def test_a_side_dated_only_by_its_year_still_ranks_by_it(db_session):
    _, b, _, media_b, candidate_uuid = await _make_pair(
        db_session, a_mal=90105, b_mal=90106, a_aired_from=date(2018, 1, 1),
    )
    media_b.anime_season_year = 2010
    await db_session.flush()

    item = next(it for it in await list_pending(db_session) if it.uuid == str(candidate_uuid))
    assert item.anime_a.uuid == str(b.uuid)


@pytest.mark.asyncio
async def test_list_pending_tiebreak_on_rating_count(db_session):
    """Same aired_from (both NULL): the side with more user ratings wins
    A — preserves more user data after the merge."""
    a, b, _, media_b, candidate_uuid = await _make_pair(
        db_session, a_mal=90201, b_mal=90202,
    )
    user = Users(username=f"merge-tester-{a.id}", hashed_password="x", role=RoleType.User)
    db_session.add(user)
    await db_session.flush()
    db_session.add(Ratings(rating=8.0, media_id=media_b.id, user_id=user.id))
    await db_session.flush()

    items = await list_pending(db_session)
    item = next(it for it in items if it.uuid == str(candidate_uuid))
    assert item.anime_a.uuid == str(b.uuid)
    assert item.anime_a.rating_count == 1
    assert item.anime_b.rating_count == 0


@pytest.mark.asyncio
async def test_list_pending_falls_back_to_anime_id(db_session):
    """Tied on aired_from + rating_count: lower-id anime stays as A."""
    a, b, _, _, candidate_uuid = await _make_pair(
        db_session, a_mal=90301, b_mal=90302,
    )
    items = await list_pending(db_session)
    item = next(it for it in items if it.uuid == str(candidate_uuid))
    a_id, _ = sorted((a.id, b.id))
    keeper_uuid = str((a if a.id == a_id else b).uuid)
    assert item.anime_a.uuid == keeper_uuid


@pytest.mark.asyncio
async def test_merge_keep_uuid_swaps_direction(db_session):
    """keep_uuid pointing at the table's anime_b causes the merge to keep
    that side and delete the original anime_a instead."""
    a, b, _, _, candidate_uuid = await _make_pair(
        db_session, a_mal=90401, b_mal=90402,
    )
    a_id, b_id = sorted((a.id, b.id))
    table_a = a if a.id == a_id else b
    table_b = b if b.id == b_id else a

    surviving_uuid = await merge(db_session, uuid=candidate_uuid, keep_uuid=table_b.uuid)
    assert surviving_uuid == str(table_b.uuid)
    assert await db_session.get(Anime, table_a.id) is None
    assert await db_session.get(Anime, table_b.id) is not None


@pytest.mark.asyncio
async def test_merge_keep_uuid_default_keeps_anime_a(db_session):
    """Omitting keep_uuid preserves the table's anime_a (back-compat with
    the original behavior)."""
    a, b, _, _, candidate_uuid = await _make_pair(
        db_session, a_mal=90501, b_mal=90502,
    )
    a_id, b_id = sorted((a.id, b.id))
    table_a = a if a.id == a_id else b
    table_b = b if b.id == b_id else a

    surviving_uuid = await merge(db_session, uuid=candidate_uuid)
    assert surviving_uuid == str(table_a.uuid)
    assert await db_session.get(Anime, table_b.id) is None


@pytest.mark.asyncio
async def test_merge_redetects_against_third_anime(db_session):
    """Three-way duplicate scenario: pending candidates A-B and B-C exist.
    Merging A-B cascades B-C away (B is deleted), but B's media now sits
    under A. If A and C now match per the detector, A-C should be flagged
    so the admin doesn't lose the duplicate signal."""
    studio = Studio(name="Re-detect Studio")
    db_session.add(studio)
    await db_session.flush()

    # A and B share studio + match titles via containment ("Show" ⊂ "Show 2").
    # Anime mal_id + title mirror the anchor media so reclassify_anime
    # treats the row as in-sync (matches create_anime_from_media's flow).
    a = Anime(mal_id=907010, title="Re-detect Show")
    b = Anime(mal_id=907020, title="Re-detect Show 2")
    # C shares studio with A but its title only matches B's media title —
    # so before the merge, A-C wouldn't flag (low title score), but after
    # the merge B's media sits under A and the detector should re-score.
    c = Anime(mal_id=907030, title="Re-detect Show Side Story")
    db_session.add_all([a, b, c])
    await db_session.flush()

    media_a = Media(**media_kwargs(a.id, 907010, title="Re-detect Show"))
    media_b = Media(**media_kwargs(b.id, 907020, title="Re-detect Show 2"))
    media_c = Media(**media_kwargs(c.id, 907030, title="Re-detect Show Side Story"))
    db_session.add_all([media_a, media_b, media_c])
    await db_session.flush()
    db_session.add_all([
        MediaStudio(media_id=media_a.id, studio_id=studio.id),
        MediaStudio(media_id=media_b.id, studio_id=studio.id),
        MediaStudio(media_id=media_c.id, studio_id=studio.id),
    ])
    await db_session.flush()

    a_id, b_id = sorted((a.id, b.id))
    candidate_ab = MergeCandidate(
        anime_a_id=a_id, anime_b_id=b_id,
        similarity_score=0.9, detected_by="title_studio",
        status=MergeCandidateStatus.pending,
    )
    db_session.add(candidate_ab)
    await db_session.flush()

    survivor_uuid = await merge(db_session, uuid=candidate_ab.uuid)
    assert survivor_uuid == str((a if a.id == a_id else b).uuid)

    # The original A-B candidate is gone via cascade (B was deleted). Any
    # newly detected pair must reference the surviving anime + C.
    survivor_id = a.id if a.id == a_id else b.id
    new_pair = sorted((survivor_id, c.id))
    fresh = (await db_session.execute(
        select(MergeCandidate).where(
            MergeCandidate.anime_a_id == new_pair[0],
            MergeCandidate.anime_b_id == new_pair[1],
        )
    )).scalars().first()
    assert fresh is not None, "expected post-merge re-detection to flag survivor vs C"
    assert fresh.status == MergeCandidateStatus.pending


@pytest.mark.asyncio
async def test_merge_keep_uuid_unrelated_raises(db_session):
    """A keep_uuid that resolves to neither side must reject — almost
    always a stale frontend payload, never silently accept."""
    _, _, _, _, candidate_uuid = await _make_pair(
        db_session, a_mal=90601, b_mal=90602,
    )
    unrelated = Anime(mal_id=90699, title="Unrelated")
    db_session.add(unrelated)
    await db_session.flush()

    with pytest.raises(InvalidMergeKeepError):
        await merge(db_session, uuid=candidate_uuid, keep_uuid=unrelated.uuid)


@pytest.mark.asyncio
async def test_list_pending_includes_reclassification_preview(db_session):
    """list_pending stamps each candidate with the per-media changes
    that would land if the admin clicks merge — substance-gate
    demotions, alt-version labels, anchor flips."""
    studio = Studio(name="Preview Studio")
    db_session.add(studio)
    await db_session.flush()

    a = Anime(mal_id=940101, title="Preview TV")
    b = Anime(mal_id=940201, title="Preview Manner Movie")
    db_session.add_all([a, b])
    await db_session.flush()

    media_a = Media(**media_kwargs(
        a.id, 940101, title="Preview TV",
        media_type=MediaType.TV, relation_type=RelationType.Main,
        episodes=13, duration_seconds=1440,
        aired_from=date(2015, 1, 1),
    ))
    # B's weak Main (1-min Movie) — substance gate will demote it.
    media_b = Media(**media_kwargs(
        b.id, 940201, title="Preview Manner Movie",
        media_type=MediaType.Movie, relation_type=RelationType.Main,
        episodes=1, duration_seconds=60,
        aired_from=date(2024, 1, 1),
    ))
    db_session.add_all([media_a, media_b])
    await db_session.flush()
    db_session.add_all([
        MediaStudio(media_id=media_a.id, studio_id=studio.id),
        MediaStudio(media_id=media_b.id, studio_id=studio.id),
    ])
    await db_session.flush()

    a_id, b_id = sorted((a.id, b.id))
    candidate = MergeCandidate(
        anime_a_id=a_id, anime_b_id=b_id,
        similarity_score=0.9, detected_by="title_studio",
        status=MergeCandidateStatus.pending,
    )
    db_session.add(candidate)
    await db_session.flush()

    items = await list_pending(db_session)
    item = next(it for it in items if it.uuid == str(candidate.uuid))
    # B's weak Main media is flagged for demotion to side_story.
    preview_by_uuid = {p.media_uuid: p for p in item.pending_reclassifications}
    pending = preview_by_uuid.get(str(media_b.uuid))
    assert pending is not None
    assert pending.old_relation_type == "main"
    assert pending.new_relation_type == "side_story"
    # A's strong Main stays Main → not in the preview.
    assert str(media_a.uuid) not in preview_by_uuid


@pytest.mark.asyncio
async def test_merge_reconnects_main_chain_via_bridge_edges(db_session):
    """Dr. Stone split-merge shape: A holds S1 + a substance-failing
    TVSpecial bridge that has a sequel edge to B's S2. The bridge edge
    was persisted in the sidecar even though it pointed outside A's
    graph at scrape time. After merge, the consolidated classifier
    must traverse the bridge so S2 ends up as `main` (not `side_story`
    via the broken-chain fallback). Bridge itself stays side_story via
    the substance gate; the chain continues past it."""
    studio = Studio(name="Bridge Studio")
    db_session.add(studio)
    await db_session.flush()

    a = Anime(mal_id=970101, title="Bridge S1")
    b = Anime(mal_id=970301, title="Bridge S2")
    db_session.add_all([a, b])
    await db_session.flush()

    s1 = Media(**media_kwargs(
        a.id, 970101, title="Bridge S1",
        media_type=MediaType.TV, relation_type=RelationType.Main,
        episodes=24, duration_seconds=1440,
        aired_from=date(2019, 7, 5),
    ))
    # The bridge: TVSpecial with 1 ep — fails substance, will be
    # side_story. But the closure walks through it as long as the
    # sequel edges are present.
    bridge = Media(**media_kwargs(
        a.id, 970201, title="Bridge Special",
        media_type=MediaType.TVSpecial, relation_type=RelationType.SideStory,
        episodes=1, duration_seconds=1440,
        aired_from=date(2022, 7, 10),
    ))
    s2 = Media(**media_kwargs(
        b.id, 970301, title="Bridge S2",
        media_type=MediaType.TV, relation_type=RelationType.Main,
        episodes=22, duration_seconds=1440,
        aired_from=date(2023, 4, 6),
    ))
    db_session.add_all([s1, bridge, s2])
    await db_session.flush()
    # Bridge sidecar persists the sequel-to-S2 edge despite S2 living
    # under B at scrape time — this is exactly what the post-fix BFS
    # now writes (no more dangling-edge filter at storage).
    db_session.add_all([
        MediaRelationEdges(media_id=s1.id, edges=[[970201, "sequel"]]),
        MediaRelationEdges(media_id=bridge.id, edges=[
            [970101, "prequel"], [970301, "sequel"],
        ]),
        MediaRelationEdges(media_id=s2.id, edges=[[970201, "prequel"]]),
        MediaStudio(media_id=s1.id, studio_id=studio.id),
        MediaStudio(media_id=bridge.id, studio_id=studio.id),
        MediaStudio(media_id=s2.id, studio_id=studio.id),
    ])
    await db_session.flush()

    a_id, b_id = sorted((a.id, b.id))
    candidate = MergeCandidate(
        anime_a_id=a_id, anime_b_id=b_id,
        similarity_score=0.9, detected_by="title_studio",
        status=MergeCandidateStatus.pending,
    )
    db_session.add(candidate)
    await db_session.flush()

    await merge(db_session, uuid=candidate.uuid)

    # Re-read both media to verify classification.
    refreshed = {
        m.mal_id: m for m in (await db_session.execute(
            select(Media).where(Media.mal_id.in_([970101, 970201, 970301]))
        )).scalars().all()
    }
    assert refreshed[970101].relation_type == RelationType.Main, "S1 anchor stays main"
    assert refreshed[970301].relation_type == RelationType.Main, "S2 reached via bridge — main"
    assert refreshed[970201].relation_type == RelationType.SideStory, "bridge demoted by substance gate"


@pytest.mark.asyncio
async def test_merge_demotes_weak_main_from_loser(db_session):
    """Overlord 13063 ⇄ 13064 shape: A is a substance-passing TV that's
    already classified as Main. B is a standalone 1-min Movie also
    classified Main (since it was the only media in B's anime). After
    merging A←B, the classifier runs over A's consolidated media set
    and demotes B's weak Main to SideStory via the substance gate."""
    studio = Studio(name="Weak-Demote Studio")
    db_session.add(studio)
    await db_session.flush()

    a = Anime(mal_id=950101, title="Demote TV")
    b = Anime(mal_id=950201, title="Demote Manner Movie")
    db_session.add_all([a, b])
    await db_session.flush()

    media_a = Media(**media_kwargs(
        a.id, 950101, title="Demote TV",
        media_type=MediaType.TV, relation_type=RelationType.Main,
        episodes=13, duration_seconds=1440,
        aired_from=date(2015, 1, 1),
    ))
    media_b = Media(**media_kwargs(
        b.id, 950201, title="Demote Manner Movie",
        media_type=MediaType.Movie, relation_type=RelationType.Main,
        episodes=1, duration_seconds=60,
        aired_from=date(2024, 1, 1),
    ))
    db_session.add_all([media_a, media_b])
    await db_session.flush()
    db_session.add_all([
        MediaStudio(media_id=media_a.id, studio_id=studio.id),
        MediaStudio(media_id=media_b.id, studio_id=studio.id),
    ])
    await db_session.flush()

    a_id, b_id = sorted((a.id, b.id))
    candidate = MergeCandidate(
        anime_a_id=a_id, anime_b_id=b_id,
        similarity_score=0.9, detected_by="title_studio",
        status=MergeCandidateStatus.pending,
    )
    db_session.add(candidate)
    await db_session.flush()

    await merge(db_session, uuid=candidate.uuid)

    refreshed_b_media = (await db_session.execute(
        select(Media).where(Media.mal_id == 950201)
    )).scalar_one()
    assert refreshed_b_media.relation_type == RelationType.SideStory


@pytest.mark.asyncio
async def test_merge_survives_spoiler_refresh_failure(db_session, monkeypatch):
    """Post-commit `refresh_spoiler_cache_for_anime_ids` failure must NOT
    raise out of merge — the merge itself is already durably committed,
    so a 5xx would trick admin into retrying an already-resolved
    candidate and hitting AlreadyResolvedError. Mirrors the sweep
    dispatcher's soft-warn pattern."""
    from app.services import merge_candidate_service

    async def _boom(_db, _anime_ids):
        raise RuntimeError("spoiler cache unavailable")

    monkeypatch.setattr(
        merge_candidate_service,
        "refresh_spoiler_cache_for_anime_ids",
        _boom,
    )

    a, b, _, _, candidate_uuid = await _make_pair(
        db_session, a_mal=90601, b_mal=90602,
    )
    a_id, b_id = sorted((a.id, b.id))
    table_a = a if a.id == a_id else b
    table_b = b if b.id == b_id else a

    surviving_uuid = await merge(db_session, uuid=candidate_uuid)
    # Merge landed despite the failure.
    assert surviving_uuid == str(table_a.uuid)
    assert await db_session.get(Anime, table_b.id) is None


@pytest.mark.asyncio
async def test_list_dismissed_excludes_pending_and_stamps_dismissed_at(db_session):
    """A dismissed candidate leaves the pending list and appears in the
    dismissed history with `dismissed_at` set."""
    _, _, _, _, candidate_uuid = await _make_pair(db_session, a_mal=90701, b_mal=90702)
    # Still pending → absent from the dismissed history.
    assert all(it.uuid != str(candidate_uuid) for it in await list_dismissed(db_session))

    await dismiss(db_session, candidate_uuid)

    item = next(it for it in await list_dismissed(db_session) if it.uuid == str(candidate_uuid))
    assert item.dismissed_at is not None
    # And no longer in the pending queue.
    assert all(it.uuid != str(candidate_uuid) for it in await list_pending(db_session))


@pytest.mark.asyncio
async def test_delete_decision_resurfaces_the_pair(db_session):
    """delete_decision hard-deletes the dismissed row so re-detection can
    resurface the pair."""
    _, _, _, _, candidate_uuid = await _make_pair(db_session, a_mal=90711, b_mal=90712)
    await dismiss(db_session, candidate_uuid)
    assert any(it.uuid == str(candidate_uuid) for it in await list_dismissed(db_session))

    await delete_decision(db_session, candidate_uuid)
    row = (await db_session.execute(
        select(MergeCandidate).where(MergeCandidate.uuid == candidate_uuid)
    )).scalars().first()
    assert row is None


@pytest.mark.asyncio
async def test_delete_decision_rejects_non_dismissed(db_session):
    """A pending row isn't deletable via delete_decision — it belongs to the
    live queue, not the dismissed history."""
    _, _, _, _, candidate_uuid = await _make_pair(db_session, a_mal=90721, b_mal=90722)
    with pytest.raises(MergeCandidateNotFoundError):
        await delete_decision(db_session, candidate_uuid)
    row = (await db_session.execute(
        select(MergeCandidate).where(MergeCandidate.uuid == candidate_uuid)
    )).scalars().first()
    assert row is not None


async def test_merge_carries_a_relation_link_over_to_the_survivor(db_session):
    """MAL links B to C, and that pair goes with B. Without studios no title signal can fire, so
    A-C comes back by the link alone."""
    a, _ = await standalone(db_session, 960010)
    b, media_b = await standalone(db_session, 960020)
    c, media_c = await standalone(db_session, 960030)
    db_session.add(MediaRelationEdges(media_id=media_b.id, edges=[[media_c.mal_id, "sequel"]]))
    await pending_merge(db_session, b.id, c.id)
    pair = await pending_merge(db_session, a.id, b.id)

    await merge(db_session, uuid=pair.uuid, keep_uuid=a.uuid)

    fresh = await MergeCandidateDAO().get_by_field(db_session, anime_a_id=a.id, anime_b_id=c.id)
    assert fresh is not None
    assert (fresh.status, fresh.detected_by) == (MergeCandidateStatus.pending, DETECTOR_RELATION_LINK)


async def test_merge_withdraws_the_deletion_of_what_it_took_in(db_session):
    a, _ = await standalone(db_session, 960040)
    b, media_b = await standalone(db_session, 960050, **low_signal_columns())
    await detect_low_signal_candidates(db_session)
    assert await queued_for_deletion(db_session, [media_b.mal_id])
    pair = await pending_merge(db_session, a.id, b.id)

    await merge(db_session, uuid=pair.uuid, keep_uuid=a.uuid)

    assert await queued_for_deletion(db_session, [media_b.mal_id]) == {}


async def test_dismissing_the_last_merge_of_a_low_signal_entry_proposes_its_deletion(db_session):
    entry, media = await standalone(db_session, 960060, **low_signal_columns())
    first = await pending_merge(db_session, entry.id, (await standalone(db_session, 960070))[0].id)
    second = await pending_merge(db_session, entry.id, (await standalone(db_session, 960080))[0].id)

    await dismiss(db_session, first.uuid)
    assert await queued_for_deletion(db_session, [media.mal_id]) == {}, "the second merge could still take it in"

    await dismiss(db_session, second.uuid)
    assert set(await queued_for_deletion(db_session, [media.mal_id])) == {media.mal_id}


async def test_merge_raises_an_entry_only_the_absorbed_side_held_back(db_session):
    """B's pending pair with C goes with B, and A-C was already dismissed, so nothing holds C now."""
    a, _ = await standalone(db_session, 960090)
    b, _ = await standalone(db_session, 960100)
    c, media_c = await standalone(db_session, 960110, **low_signal_columns())
    await dismiss(db_session, (await pending_merge(db_session, a.id, c.id)).uuid)
    await pending_merge(db_session, b.id, c.id)
    pair = await pending_merge(db_session, a.id, b.id)
    await detect_low_signal_candidates(db_session)
    assert await queued_for_deletion(db_session, [media_c.mal_id]) == {}

    await merge(db_session, uuid=pair.uuid, keep_uuid=a.uuid)

    assert set(await queued_for_deletion(db_session, [media_c.mal_id])) == {media_c.mal_id}


def _season(year: int) -> dict:
    return {"episodes": 12, "duration_seconds": 1440, "aired_from": date(year, 4, 1)}


async def _parent_and_spin_off(db, base: int) -> tuple[Anime, Anime, list[Media], MergeCandidate]:
    """A parent series whose row also holds the first season of a spin-off, and the spin-off's
    own row with the second: the merge that has to come before the split. Returns the parent, the
    spin-off, the spin-off's seasons and the pending pair, whose table order puts the spin-off first."""
    spin_off, second = await standalone(db, base + 3, **_season(2017))
    parent, main = await standalone(db, base + 1, **_season(2010))
    first = Media(**media_kwargs(parent.id, base + 2, **_season(2015)))
    db.add(first)
    await db.flush()
    db.add_all([
        MediaRelationEdges(media_id=main.id, edges=[[base + 2, "side_story"]]),
        MediaRelationEdges(media_id=first.id, edges=[[base + 3, "sequel"]]),
    ])
    pair = await pending_merge(db, parent.id, spin_off.id)
    assert pair.anime_a_id == spin_off.id
    return parent, spin_off, [first, second], pair


async def _following_split(db, pair_uuid: UUID):
    return next(i for i in await list_pending(db) if i.uuid == str(pair_uuid)).following_split


async def test_the_card_shows_the_split_the_merge_then_raises(db_session):
    parent, spin_off, seasons, pair = await _parent_and_spin_off(db_session, 970000)

    split = await _following_split(db_session, pair.uuid)

    assert [[(m.media_uuid, m.anime_uuid) for m in cluster] for cluster in split.clusters] == [
        [(str(seasons[0].uuid), str(parent.uuid)), (str(seasons[1].uuid), str(spin_off.uuid))],
    ]
    assert set(split.raised_if_kept) == {str(parent.uuid), str(spin_off.uuid)}

    pair_uuid, parent_uuid, parent_id, mal_ids = pair.uuid, parent.uuid, parent.id, [s.mal_id for s in seasons]
    # The list and the merge are two requests in the app, so the merge starts on a fresh session.
    db_session.expunge_all()
    await merge(db_session, uuid=pair_uuid, keep_uuid=parent_uuid)
    raised = (await db_session.execute(
        select(SplitCandidate).where(SplitCandidate.anime_id == parent_id)
    )).scalar_one()
    assert [c["member_mal_ids"] for c in raised.clusters] == [mal_ids]


@pytest.mark.parametrize("status", [
    SplitCandidateStatus.pending, SplitCandidateStatus.dismissed, SplitCandidateStatus.split,
])
async def test_a_split_already_raised_for_a_side_does_not_follow_when_that_side_is_kept(db_session, status):
    parent, spin_off, seasons, pair = await _parent_and_spin_off(db_session, 970010)
    mal_ids = [s.mal_id for s in seasons]
    db_session.add(SplitCandidate(
        anime_id=parent.id, clusters=[split_cluster(mal_ids[0], mal_ids)], status=status, detected_by="scrape",
    ))
    await db_session.flush()

    assert (await _following_split(db_session, pair.uuid)).raised_if_kept == [str(spin_off.uuid)]


async def test_a_dismissed_split_follows_again_beside_a_new_one(db_session):
    """Detection compares the whole set of clusters, so the one already dismissed is listed too."""
    parent, spin_off, seasons, pair = await _parent_and_spin_off(db_session, 970020)
    mal_ids = [s.mal_id for s in seasons]
    others = [Media(**media_kwargs(spin_off.id, mal_id, **_season(2019))) for mal_id in (970027, 970028)]
    db_session.add_all([*others, SplitCandidate(
        anime_id=parent.id, clusters=[split_cluster(mal_ids[0], mal_ids)],
        status=SplitCandidateStatus.dismissed, detected_by="scrape",
    )])
    await db_session.flush()
    db_session.add(MediaRelationEdges(media_id=others[0].id, edges=[[970028, "sequel"]]))

    split = await _following_split(db_session, pair.uuid)

    assert [[m.title for m in cluster] for cluster in split.clusters] == [
        [f"M{mal_id}" for mal_id in mal_ids], ["M970027", "M970028"],
    ]
    assert str(parent.uuid) in split.raised_if_kept


async def test_a_merge_without_a_separate_series_shows_no_split(db_session):
    *_, candidate_uuid = await _make_pair(db_session, a_mal=970030, b_mal=970040)
    assert await _following_split(db_session, candidate_uuid) is None
