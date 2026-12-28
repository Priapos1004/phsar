"""What `save_search_results` persists, and what it refuses."""

import pytest
from sqlalchemy import String, cast, select
from sqlalchemy.orm import selectinload

from app.exceptions import MalIdAlreadyExistsError
from app.models.anime import Anime
from app.models.media import AgeRating, Media, MediaType, OriginalSource, RelationType
from app.models.media_genre import MediaGenre
from app.models.media_studio import MediaStudio
from app.schemas.media_schema import MediaUnconnected
from app.schemas.search_schema import SearchResultDB
from app.services.save_service import save_search_results
from app.services.spoiler_service import get_visible_media_ids
from tests._helpers import (
    low_signal_columns,
    make_user,
    media_kwargs,
    queued_for_deletion,
    split_cluster,
)


def _media(mal_id: int, title: str, relation: RelationType) -> MediaUnconnected:
    return MediaUnconnected(
        mal_id=mal_id, mal_url=f"https://example/{mal_id}",
        title=title, name_eng=None, name_jap=None,
        media_type=MediaType.TV, relation_type=relation,
        age_rating=None, description=None, original_source=None,
        cover_image=None, score=None, scored_by=0,
        episodes=12, anime_season_name=None, anime_season_year=None,
        airing_status="Finished Airing", aired_from=None, aired_to=None, aired_to_year=None,
        duration=None, duration_seconds=1440,
        genres=[], studio=[],
    )


def _single(mal_id: int, **fields) -> SearchResultDB:
    """One anime of one main media."""
    media = _media(mal_id, f"Show {mal_id}", RelationType.Main)
    return SearchResultDB(unconnected_media_list=[media.model_copy(update=fields)], edges=[])


async def test_save_search_results_persists_edges_per_media(db_session):
    """SearchResultDB carries per-anime edges; save_search_results
    projects per-source onto each MediaRelationEdges row."""
    result = SearchResultDB(
        unconnected_media_list=[
            _media(900_001, "Test TV", RelationType.Main),
            _media(900_002, "Test TV S2", RelationType.Main),
            _media(900_003, "Test Side", RelationType.SideStory),
        ],
        edges=[
            (900_001, 900_002, "sequel"),
            (900_001, 900_003, "side_story"),
            (900_002, 900_001, "prequel"),
        ],
    )
    await save_search_results(db_session, [result])

    stmt = (
        select(Anime)
        .where(Anime.mal_id == 900_001)
        .options(selectinload(Anime.media).selectinload(Media.relation_edges))
    )
    anime = (await db_session.execute(stmt)).scalar_one()
    edges_by_mal = {m.mal_id: m.relation_edges.edges for m in anime.media}

    # Sidecars exist and carry just the per-source projection.
    assert edges_by_mal[900_001] == [[900_002, "sequel"], [900_003, "side_story"]]
    assert edges_by_mal[900_002] == [[900_001, "prequel"]]
    assert edges_by_mal[900_003] == []


async def test_enum_columns_store_their_label(db_session):
    """A `values_callable` enum column persists the member's VALUE ("Light Novel"), not its name
    (`LightNovel`). Both members here have a name that differs from their value, so
    either column losing it fails."""
    await save_search_results(db_session, [
        _single(900_020, original_source=OriginalSource.LightNovel, age_rating=AgeRating.PG13),
    ])

    stored = (await db_session.execute(
        select(cast(Media.original_source, String), cast(Media.age_rating, String))
        .where(Media.mal_id == 900_020)
    )).one()
    assert tuple(stored) == ("Light Novel", "PG-13 - Teens 13 or older")


async def test_save_search_results_emits_split_candidate_on_disjoint_chains(db_session):
    """When SearchResultDB.disjoint_franchises is non-empty (third pass
    found contamination), save_search_results queues a SplitCandidate row
    pointing at the new Anime so admin can review + split. Pins the
    BNHA→Vigilante scrape-time flow.
    """
    from app.models.split_candidate import SplitCandidate, SplitCandidateStatus

    result = SearchResultDB(
        unconnected_media_list=[
            _media(900_020, "BNHA-like S1", RelationType.Main),
            _media(900_021, "Vigilante-like S1", RelationType.SideStory),
        ],
        edges=[
            (900_020, 900_021, "spin-off"),
            # The bridge edge that find_disjoint_franchises uses; we
            # don't re-run detection here — the caller provided the
            # already-computed cluster payload below.
        ],
        disjoint_franchises=[
            split_cluster(900_021, [900_021, 900_022], [[900_020, 900_021, "spin-off"]])
        ],
    )
    await save_search_results(db_session, [result])

    stmt = (
        select(SplitCandidate)
        .join(Anime, Anime.id == SplitCandidate.anime_id)
        .where(Anime.mal_id == 900_020)
    )
    candidate = (await db_session.execute(stmt)).scalar_one()
    assert candidate.status == SplitCandidateStatus.pending
    assert candidate.detected_by == "scrape"
    assert candidate.clusters == [
        split_cluster(900_021, [900_021, 900_022], [[900_020, 900_021, "spin-off"]])
    ]


async def test_save_search_results_clean_graph_no_split_candidate(db_session):
    """A clean scrape (no disjoint_franchises in the SearchResultDB) does
    NOT create a SplitCandidate row. Pins the no-false-positive property
    on the common path.
    """
    from app.models.split_candidate import SplitCandidate

    await save_search_results(db_session, [_single(900_030)])

    stmt = (
        select(SplitCandidate)
        .join(Anime, Anime.id == SplitCandidate.anime_id)
        .where(Anime.mal_id == 900_030)
    )
    candidates = (await db_session.execute(stmt)).scalars().all()
    assert candidates == []


async def test_every_saved_row_gets_its_freshness_sidecar(db_session):
    await save_search_results(db_session, [_single(900_040)])

    anime = (await db_session.execute(
        select(Anime).where(Anime.mal_id == 900_040)
        .options(selectinload(Anime.freshness), selectinload(Anime.media).selectinload(Media.freshness))
    )).scalar_one()
    assert anime.freshness.last_checked_at is None
    assert anime.freshness.stable_check_count == 0
    (media,) = anime.media
    assert media.freshness.last_checked_at is None


async def test_a_saved_media_links_its_genres_and_studios(db_session):
    await save_search_results(db_session, [_single(900_043, genres=["Action"], studio=["Save Test Studio"])])

    media = (await db_session.execute(
        select(Media).where(Media.mal_id == 900_043).options(
            selectinload(Media.media_genre).selectinload(MediaGenre.genre),
            selectinload(Media.media_studio).selectinload(MediaStudio.studio),
        )
    )).scalar_one()
    assert [link.genre.name for link in media.media_genre] == ["Action"]
    assert [link.studio.name for link in media.media_studio] == ["Save Test Studio"]


@pytest.mark.parametrize(("anime_mal_id", "media_mal_id"), [(900_041, 900_044), (900_044, 900_041)], ids=["anime", "media"])
async def test_a_known_mal_id_is_refused(db_session, anime_mal_id, media_mal_id):
    anime = Anime(mal_id=anime_mal_id, title="Already here")
    db_session.add(anime)
    await db_session.flush()
    db_session.add(Media(**media_kwargs(anime.id, media_mal_id)))
    await db_session.flush()
    with pytest.raises(MalIdAlreadyExistsError):
        await save_search_results(db_session, [_single(900_041)])


async def test_a_new_anime_reaches_an_existing_users_spoiler_cache(db_session):
    user = await make_user(db_session, "savespoileruser")
    await save_search_results(db_session, [_single(900_042)])

    media_id = (await db_session.execute(select(Media.id).where(Media.mal_id == 900_042))).scalar_one()
    assert media_id in await get_visible_media_ids(db_session, user.id)


async def test_a_save_updates_the_delete_queue(db_session):
    """An old entry nobody voted on is proposed by the scrape that adds it. One that MAL links to
    another anime waits for that merge, and so does the entry it is linked to, which was already
    proposed: the merge pair has to exist before the low-signal pass runs."""
    await save_search_results(db_session, [_single(900_050, **low_signal_columns())])
    assert set(await queued_for_deletion(db_session, [900_050])) == {900_050}

    sequel = _single(900_051, **low_signal_columns())
    sequel.edges = [(900_051, 900_050, "prequel")]
    await save_search_results(db_session, [sequel])
    assert await queued_for_deletion(db_session, [900_050, 900_051]) == {}
