"""Tests for split_candidate_service: dismiss + execute_split lifecycle.

Detection-side coverage lives in test_relation_classifier.py (the pure
`find_disjoint_franchises` function). This file pins the service that
acts on those detections — creating new anime, re-parenting media,
preserving Ratings via Media UUID stability.
"""

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import selectinload

from app.daos.merge_candidate_dao import MergeCandidateDAO
from app.daos.split_candidate_dao import SplitCandidateDAO
from app.exceptions import (
    SplitCandidateAlreadyResolvedError,
    SplitCandidateNotFoundError,
    SplitCandidateStaleError,
)
from app.models.anime import Anime
from app.models.media import Media, RelationType
from app.models.media_relation_edges import MediaRelationEdges
from app.models.merge_candidate import MergeCandidateStatus
from app.models.split_candidate import SplitCandidate, SplitCandidateStatus
from app.services.merge_detection_service import DETECTOR_RELATION_LINK
from app.services.split_candidate_service import (
    delete_decision,
    dismiss,
    execute_split,
    list_dismissed,
)
from tests._helpers import (
    low_signal_columns,
    media_kwargs,
    queued_for_deletion,
    split_cluster,
    standalone,
)


async def _make_bnha_with_vigilante_candidate(db_session):
    """Build a BNHA-shape contaminated anime + pending SplitCandidate for
    the Vigilante cluster. Returns the source Anime + its media + the
    SplitCandidate uuid.

    Shape: BNHA S1 (TV, main, anchor) ← spin-off → Vigilante S1 (TV,
    side_story) ← sequel → Vigilante S2 (TV, side_story).
    """
    bnha = Anime(mal_id=931964, title="BNHA-like")
    db_session.add(bnha)
    await db_session.flush()

    bnha_s1 = Media(**media_kwargs(
        bnha.id, 931964, title="BNHA S1",
        relation_type=RelationType.Main, episodes=13, duration_seconds=1440,
    ))
    vig_s1 = Media(**media_kwargs(
        bnha.id, 960593, title="Vigilante S1",
        relation_type=RelationType.SideStory, episodes=13, duration_seconds=1440,
    ))
    vig_s2 = Media(**media_kwargs(
        bnha.id, 961942, title="Vigilante S2",
        relation_type=RelationType.SideStory, episodes=13, duration_seconds=1440,
    ))
    db_session.add_all([bnha_s1, vig_s1, vig_s2])
    await db_session.flush()

    # Sidecars: BNHA→Vigilante via spin-off, Vigilante S1↔S2 via sequel.
    db_session.add_all([
        MediaRelationEdges(media_id=bnha_s1.id, edges=[[960593, "spin-off"]]),
        MediaRelationEdges(media_id=vig_s1.id, edges=[
            [931964, "parent_story"], [961942, "sequel"],
        ]),
        MediaRelationEdges(media_id=vig_s2.id, edges=[[960593, "prequel"]]),
    ])

    candidate = SplitCandidate(
        anime_id=bnha.id,
        clusters=[split_cluster(960593, [960593, 961942], [[931964, 960593, "spin-off"]])],
        status=SplitCandidateStatus.pending,
        detected_by="scrape",
    )
    db_session.add(candidate)
    await db_session.flush()
    return bnha, [bnha_s1, vig_s1, vig_s2], candidate.uuid


async def _splits_of(db_session, anime):
    """Every candidate of the anime, as its status and its first cluster's mal_ids."""
    rows = await db_session.execute(
        select(SplitCandidate.status, SplitCandidate.clusters).where(SplitCandidate.anime_id == anime.id)
    )
    return sorted((status, sorted(clusters[0]["member_mal_ids"])) for status, clusters in rows.tuples())


@pytest.mark.asyncio
async def test_execute_split_creates_new_anime_and_reparents_media(db_session):
    """Splitting the Vigilante cluster: a new Anime row appears for
    Vigilante, the two Vigilante Media rows re-parent under it, and the
    source anime loses those 2 from its media list."""
    bnha, media, candidate_uuid = await _make_bnha_with_vigilante_candidate(db_session)
    _bnha_s1, _vig_s1, _vig_s2 = media
    original_bnha_uuid = str(bnha.uuid)

    surviving_uuid, new_anime_uuids = await execute_split(db_session, candidate_uuid)

    # New anime for Vigilante.
    assert len(new_anime_uuids) == 1
    new_anime_uuid = new_anime_uuids[0]
    assert new_anime_uuid != original_bnha_uuid

    # The Vigilante anime row exists with 2 media (S1+S2).
    new_anime = (await db_session.execute(
        select(Anime).where(Anime.uuid == new_anime_uuid)
        .options(selectinload(Anime.media))
    )).scalar_one()
    assert new_anime.mal_id == 960593  # the suggested anchor
    assert {m.mal_id for m in new_anime.media} == {960593, 961942}

    # BNHA still has its S1 media, now alone.
    bnha_after = (await db_session.execute(
        select(Anime).where(Anime.uuid == original_bnha_uuid)
        .options(selectinload(Anime.media))
    )).scalar_one()
    assert {m.mal_id for m in bnha_after.media} == {931964}

    # Candidate marked split.
    cand = (await db_session.execute(
        select(SplitCandidate).where(SplitCandidate.uuid == candidate_uuid)
    )).scalar_one()
    assert cand.status == SplitCandidateStatus.split

    # Surviving uuid returned is BNHA's.
    assert surviving_uuid == original_bnha_uuid


@pytest.mark.asyncio
async def test_execute_split_preserves_media_uuids(db_session):
    """The Vigilante Media rows keep their UUIDs across the split —
    only their anime_id changes. Pins the rating-safety property: any
    Rating row pointing at Media.uuid stays attached to the same media
    after split, just under a different anime parent."""
    bnha, media, candidate_uuid = await _make_bnha_with_vigilante_candidate(db_session)
    _, vig_s1, vig_s2 = media
    vig_s1_uuid_before = str(vig_s1.uuid)
    vig_s2_uuid_before = str(vig_s2.uuid)

    await execute_split(db_session, candidate_uuid)

    # Re-fetch by id (id is stable, UUID lookup also works).
    vig_s1_after = await db_session.get(Media, vig_s1.id)
    vig_s2_after = await db_session.get(Media, vig_s2.id)
    assert str(vig_s1_after.uuid) == vig_s1_uuid_before
    assert str(vig_s2_after.uuid) == vig_s2_uuid_before
    # Both Media rows now point at the new Vigilante anime.
    assert vig_s1_after.anime_id == vig_s2_after.anime_id
    assert vig_s1_after.anime_id != bnha.id


@pytest.mark.asyncio
async def test_dismiss_leaves_db_untouched(db_session):
    """Dismiss just flips status. No anime created, no media re-parented."""
    bnha, media, candidate_uuid = await _make_bnha_with_vigilante_candidate(db_session)
    _bnha_s1, _vig_s1, _vig_s2 = media

    await dismiss(db_session, candidate_uuid)

    cand = (await db_session.execute(
        select(SplitCandidate).where(SplitCandidate.uuid == candidate_uuid)
    )).scalar_one()
    assert cand.status == SplitCandidateStatus.dismissed

    # BNHA still owns all 3 media — nothing was moved.
    bnha_after = (await db_session.execute(
        select(Anime).where(Anime.id == bnha.id)
        .options(selectinload(Anime.media))
    )).scalar_one()
    assert {m.mal_id for m in bnha_after.media} == {931964, 960593, 961942}


@pytest.mark.asyncio
async def test_dismiss_is_sticky_against_re_detection(db_session):
    """Pre-fix: dismissing a candidate just flipped status to dismissed,
    but the next detection's existence check filtered to pending only
    and re-inserted a fresh candidate with the same signature. The fix
    checks ALL prior rows (pending OR dismissed) for matching cluster
    signature before inserting, honoring the admin's "no"."""
    bnha, _, candidate_uuid = await _make_bnha_with_vigilante_candidate(db_session)
    await dismiss(db_session, candidate_uuid)
    await db_session.flush()

    same_clusters = [split_cluster(960593, [960593, 961942], [[931964, 960593, "spin-off"]])]
    inserted = await SplitCandidateDAO().upsert_pending(
        db_session, bnha.id, same_clusters, detected_by="scrape",
    )
    assert inserted is False

    pending_count = (await db_session.execute(
        select(SplitCandidate).where(
            SplitCandidate.anime_id == bnha.id,
            SplitCandidate.status == SplitCandidateStatus.pending,
        )
    )).scalars().all()
    assert pending_count == []


async def test_a_changed_split_replaces_the_one_still_pending(db_session):
    """Nobody decided on the replaced one, so its clusters can be raised again."""
    bnha, _, _ = await _make_bnha_with_vigilante_candidate(db_session)
    first, changed = [960593, 961942], [960593, 961942, 961943]

    for members in (changed, first):
        assert await SplitCandidateDAO().upsert_pending(
            db_session, bnha.id, [split_cluster(960593, members)], detected_by="scrape",
        )
        assert await _splits_of(db_session, bnha) == [(SplitCandidateStatus.pending, members)]


async def test_a_pending_split_takes_the_anchor_detection_now_picks(db_session):
    """With the old one, executing it fails as stale and asks for the detection that just ran."""
    bnha, _, candidate_uuid = await _make_bnha_with_vigilante_candidate(db_session)

    assert not await SplitCandidateDAO().upsert_pending(
        db_session, bnha.id, [split_cluster(961942, [960593, 961942])], detected_by="scrape",
    )

    [(uuid, clusters)] = (await db_session.execute(
        select(SplitCandidate.uuid, SplitCandidate.clusters).where(SplitCandidate.anime_id == bnha.id)
    )).tuples()
    assert (uuid, clusters[0]["suggested_anchor_mal_id"]) == (candidate_uuid, 961942)


async def test_a_pending_split_goes_when_detection_finds_one_already_decided(db_session):
    bnha, _, candidate_uuid = await _make_bnha_with_vigilante_candidate(db_session)
    decided, changed = [960593, 961942], [960593, 961942, 961943]
    await dismiss(db_session, candidate_uuid)

    async def detects(members):
        return await SplitCandidateDAO().upsert_pending(
            db_session, bnha.id, [split_cluster(960593, members)], detected_by="scrape",
        )

    assert await detects(changed)
    assert not await detects(changed)
    assert await _splits_of(db_session, bnha) == [
        (SplitCandidateStatus.dismissed, decided), (SplitCandidateStatus.pending, changed),
    ]
    assert not await detects(decided)
    assert await _splits_of(db_session, bnha) == [(SplitCandidateStatus.dismissed, decided)]


async def test_a_split_that_leaves_another_behind_keeps_its_own_row(db_session):
    """Detection runs on the source again within the split and raises what is left there. The split's
    own candidate is the record of what was done, so it must not be the one replaced."""
    bnha, _, candidate_uuid = await _make_bnha_with_vigilante_candidate(db_session)
    others = [
        Media(**media_kwargs(
            bnha.id, mal_id, title=f"Other {mal_id}",
            relation_type=RelationType.SideStory, episodes=13, duration_seconds=1440,
        ))
        for mal_id in (962001, 962002)
    ]
    db_session.add_all(others)
    await db_session.flush()
    db_session.add_all([
        MediaRelationEdges(media_id=others[0].id, edges=[[931964, "parent_story"], [962002, "sequel"]]),
        MediaRelationEdges(media_id=others[1].id, edges=[[962001, "prequel"]]),
    ])
    await db_session.flush()

    await execute_split(db_session, candidate_uuid)

    assert await _splits_of(db_session, bnha) == [
        (SplitCandidateStatus.pending, [962001, 962002]), (SplitCandidateStatus.split, [960593, 961942]),
    ]


@pytest.mark.asyncio
async def test_dismiss_resolved_candidate_raises(db_session):
    """Once dismissed or split, the candidate is terminal — a second
    dismiss raises 409 instead of silently re-flipping."""
    _, _, candidate_uuid = await _make_bnha_with_vigilante_candidate(db_session)
    await dismiss(db_session, candidate_uuid)
    with pytest.raises(SplitCandidateAlreadyResolvedError):
        await dismiss(db_session, candidate_uuid)


@pytest.mark.asyncio
async def test_execute_split_on_unknown_uuid_raises(db_session):
    """An unknown candidate UUID raises 404."""
    import uuid as uuid_module
    with pytest.raises(SplitCandidateNotFoundError):
        await execute_split(db_session, uuid_module.uuid4())


@pytest.mark.asyncio
async def test_execute_split_survives_spoiler_refresh_failure(
    db_session, monkeypatch,
):
    """Post-commit `refresh_spoiler_cache_for_anime_ids` failure must NOT
    raise out of execute_split — the split itself is already durably
    committed, so a 5xx would trick admin into retrying an
    already-resolved candidate and hitting AlreadyResolvedError.
    Mirrors the sweep dispatcher's soft-warn pattern."""
    from app.services import split_candidate_service

    async def _boom(_db, _anime_ids):
        raise RuntimeError("spoiler cache unavailable")

    monkeypatch.setattr(
        split_candidate_service,
        "refresh_spoiler_cache_for_anime_ids",
        _boom,
    )

    _, _, candidate_uuid = await _make_bnha_with_vigilante_candidate(db_session)
    surviving_uuid, new_anime_uuids = await execute_split(db_session, candidate_uuid)

    # Split landed despite the failure.
    assert surviving_uuid
    assert len(new_anime_uuids) == 1
    cand = (await db_session.execute(
        select(SplitCandidate).where(SplitCandidate.uuid == candidate_uuid)
    )).scalar_one()
    assert cand.status == SplitCandidateStatus.split


@pytest.mark.asyncio
async def test_execute_split_raises_on_substance_collapse(db_session):
    """If members got demoted below the substance gate between detection
    and execute (sweep dropped episode count, MAL relabeled to a
    sub-threshold media_type) the cluster may have <2 substance-passing
    members — but the detector requires ≥2. Fail-loud so admin re-runs
    detection instead of landing a 1-media anime row that contradicts
    the rule."""
    _, media, candidate_uuid = await _make_bnha_with_vigilante_candidate(db_session)
    _, _vig_s1, vig_s2 = media

    # Collapse one Vigilante below the TV substance gate (episodes<8
    # AND duration<10min). The cluster now has only S1 passing
    # substance, so execute must raise.
    vig_s2.episodes = 1
    vig_s2.duration_seconds = 60
    await db_session.flush()

    with pytest.raises(SplitCandidateStaleError):
        await execute_split(db_session, candidate_uuid)

    # Candidate left pending — admin re-runs detection to refresh.
    cand = (await db_session.execute(
        select(SplitCandidate).where(SplitCandidate.uuid == candidate_uuid)
    )).scalar_one()
    assert cand.status == SplitCandidateStatus.pending


@pytest.mark.asyncio
async def test_list_dismissed_rebuilds_cluster_preview_with_timestamp(db_session):
    """A dismissed split candidate appears in the history with its cluster
    preview rebuilt and `dismissed_at` stamped."""
    _, _, candidate_uuid = await _make_bnha_with_vigilante_candidate(db_session)
    await dismiss(db_session, candidate_uuid)

    item = next(it for it in await list_dismissed(db_session) if it.uuid == str(candidate_uuid))
    assert item.dismissed_at is not None
    assert len(item.clusters) == 1
    assert {m.mal_id for m in item.clusters[0].members} == {960593, 961942}


@pytest.mark.asyncio
async def test_split_delete_decision_resurfaces_the_signature(db_session):
    """delete_decision deletes the dismissed row so its cluster signature can
    resurface on the next detection."""
    _, _, candidate_uuid = await _make_bnha_with_vigilante_candidate(db_session)
    await dismiss(db_session, candidate_uuid)
    assert any(it.uuid == str(candidate_uuid) for it in await list_dismissed(db_session))

    await delete_decision(db_session, candidate_uuid)
    row = (await db_session.execute(
        select(SplitCandidate).where(SplitCandidate.uuid == candidate_uuid)
    )).scalars().first()
    assert row is None


@pytest.mark.asyncio
async def test_split_delete_decision_rejects_non_dismissed(db_session):
    """A pending split candidate isn't deletable via delete_decision."""
    _, _, candidate_uuid = await _make_bnha_with_vigilante_candidate(db_session)
    with pytest.raises(SplitCandidateNotFoundError):
        await delete_decision(db_session, candidate_uuid)


async def test_a_split_that_leaves_one_low_signal_entry_proposes_its_deletion(db_session):
    _, (left_behind, *_), candidate_uuid = await _make_bnha_with_vigilante_candidate(db_session)
    await db_session.execute(update(Media).where(Media.id == left_behind.id).values(**low_signal_columns()))

    await execute_split(db_session, candidate_uuid)

    assert set(await queued_for_deletion(db_session, [left_behind.mal_id])) == {left_behind.mal_id}


async def test_a_split_pairs_the_new_anime_with_one_mal_links_it_to(db_session):
    """Without studios no title signal can fire, so the pair comes from the link alone."""
    _, (_, _, vig_s2), candidate_uuid = await _make_bnha_with_vigilante_candidate(db_session)
    third, third_media = await standalone(db_session, 961950)
    db_session.add(MediaRelationEdges(media_id=third_media.id, edges=[[vig_s2.mal_id, "prequel"]]))
    await db_session.flush()

    await execute_split(db_session, candidate_uuid)

    vigilante_id = await db_session.scalar(select(Media.anime_id).where(Media.id == vig_s2.id))
    a_id, b_id = sorted((third.id, vigilante_id))
    pair = await MergeCandidateDAO().get_by_field(db_session, anime_a_id=a_id, anime_b_id=b_id)
    assert pair is not None
    assert (pair.status, pair.detected_by) == (MergeCandidateStatus.pending, DETECTOR_RELATION_LINK)
