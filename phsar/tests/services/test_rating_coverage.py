"""Rated coverage — the per-anime "how far have I got with this" state.

Every case drives `rating_service.get_rating_coverage`, so each one covers the
grouped query in `RatingDAO.get_anime_coverage` and the ladder in `_rated_state`
together. That is deliberate: the two halves are only meaningful as a pair.

Pins: the ladder's order; that `dropped`/`on_hold` on a main hold an anime below
`main`; that a not-yet-aired media leaves both numerator and denominator; the
at-least-one-aired-main guard that stops a side story earning `all`; and that
an untouched anime is absent rather than reported untouched.
"""

import pytest

from app.models.anime import Anime
from app.models.media import Media, RelationType
from app.models.ratings import Ratings, WatchStatus
from app.schemas.media_filter_schema import RatedState
from app.services import rating_service
from tests._helpers import make_user, media_kwargs


async def _anime(db, mal_seed: int, *specs) -> tuple:
    """One anime whose media are described by `(relation_type, airing_status)`."""
    anime = Anime(mal_id=mal_seed, title=f"A{mal_seed}")
    db.add(anime)
    await db.flush()
    media = [
        Media(**media_kwargs(anime.id, mal_seed - i - 1, relation_type=rel, airing_status=status))
        for i, (rel, status) in enumerate(specs)
    ]
    db.add_all(media)
    await db.flush()
    return anime, media


def _rate(db, user, media, status=WatchStatus.completed):
    db.add(Ratings(user_id=user.id, media_id=media.id, rating=8.0, watch_status=status))


async def _state(db, user, anime_uuid) -> RatedState | None:
    rows = await rating_service.get_rating_coverage(db, user.id)
    return next((r.state for r in rows if r.anime_uuid == anime_uuid), None)


async def test_all_media_completed_reports_all(db_session):
    user = await make_user(db_session, "cov_all")
    anime, media = await _anime(
        db_session, -91000,
        (RelationType.Main, "Finished Airing"), (RelationType.SideStory, "Finished Airing"),
    )
    for m in media:
        _rate(db_session, user, m)
    await db_session.flush()
    assert await _state(db_session, user, anime.uuid) == RatedState.ALL


async def test_unrated_side_story_holds_the_anime_at_main(db_session):
    user = await make_user(db_session, "cov_main")
    anime, media = await _anime(
        db_session, -91100,
        (RelationType.Main, "Finished Airing"), (RelationType.SideStory, "Finished Airing"),
    )
    _rate(db_session, user, media[0])
    await db_session.flush()
    assert await _state(db_session, user, anime.uuid) == RatedState.MAIN


@pytest.mark.parametrize(
    ("status", "seed", "state"),
    [(WatchStatus.dropped, -91200, RatedState.DROPPED), (WatchStatus.on_hold, -91300, RatedState.ON_HOLD)],
)
async def test_an_incomplete_main_reports_its_status(db_session, status, seed, state):
    user = await make_user(db_session, f"cov_{status.value}")
    anime, media = await _anime(db_session, seed, (RelationType.Main, "Finished Airing"))
    _rate(db_session, user, media[0], status)
    await db_session.flush()
    assert await _state(db_session, user, anime.uuid) == state


async def test_dropped_side_story_still_leaves_main_reachable(db_session):
    """Bailing on a side story is not bailing on the story, so `main` survives —
    but it is still an incomplete media, so `all` does not."""
    user = await make_user(db_session, "cov_dropped_side")
    anime, media = await _anime(
        db_session, -91400,
        (RelationType.Main, "Finished Airing"), (RelationType.SideStory, "Finished Airing"),
    )
    _rate(db_session, user, media[0])
    _rate(db_session, user, media[1], WatchStatus.dropped)
    await db_session.flush()
    assert await _state(db_session, user, anime.uuid) == RatedState.MAIN


async def test_not_yet_aired_media_leaves_the_denominator(db_session):
    """An announced sequel must not hold a finished anime below `all` — nobody can
    rate it, so `all` would be unreachable for every active franchise."""
    user = await make_user(db_session, "cov_unaired")
    anime, media = await _anime(
        db_session, -91500,
        (RelationType.Main, "Finished Airing"), (RelationType.Main, "Not yet aired"),
    )
    _rate(db_session, user, media[0])
    await db_session.flush()
    assert await _state(db_session, user, anime.uuid) == RatedState.ALL


async def test_currently_airing_media_counts(db_session):
    """Episode 1 is out, so it is rateable and therefore owed."""
    user = await make_user(db_session, "cov_airing")
    anime, media = await _anime(
        db_session, -91600,
        (RelationType.Main, "Finished Airing"), (RelationType.Main, "Currently Airing"),
    )
    _rate(db_session, user, media[0])
    await db_session.flush()
    assert await _state(db_session, user, anime.uuid) == RatedState.IN_PROGRESS


async def test_completed_side_story_under_an_unaired_main_stays_in_progress(db_session):
    user = await make_user(db_session, "cov_no_main")
    anime, media = await _anime(
        db_session, -91700,
        (RelationType.Main, "Not yet aired"), (RelationType.SideStory, "Finished Airing"),
    )
    _rate(db_session, user, media[1])
    await db_session.flush()
    assert await _state(db_session, user, anime.uuid) == RatedState.IN_PROGRESS


async def test_alternative_version_counts_as_main_story(db_session):
    """`main` is MAIN_STORY_RELATIONS, not RelationType.Main — a retelling is part
    of the story, and the spoiler frontier and MAL score already read it that way."""
    user = await make_user(db_session, "cov_alt")
    anime, media = await _anime(
        db_session, -91800,
        (RelationType.Main, "Finished Airing"),
        (RelationType.AlternativeVersion, "Finished Airing"),
    )
    _rate(db_session, user, media[0])
    await db_session.flush()
    assert await _state(db_session, user, anime.uuid) == RatedState.IN_PROGRESS


async def test_untouched_anime_is_absent_from_the_response(db_session):
    user = await make_user(db_session, "cov_absent")
    anime, _ = await _anime(db_session, -91900, (RelationType.Main, "Finished Airing"))
    assert await _state(db_session, user, anime.uuid) is None


async def test_coverage_is_scoped_to_the_caller(db_session):
    user = await make_user(db_session, "cov_owner")
    other = await make_user(db_session, "cov_other")
    anime, media = await _anime(db_session, -92000, (RelationType.Main, "Finished Airing"))
    _rate(db_session, user, media[0])
    await db_session.flush()
    assert await _state(db_session, user, anime.uuid) == RatedState.ALL
    assert await _state(db_session, other, anime.uuid) is None


async def test_one_anime_s_state_reads_that_anime_alone(db_session):
    """The anime page's one state, among the user's other rated anime, agrees with the whole
    library's, and so does its rank among them."""
    user = await make_user(db_session, "cov_one")
    dropped, d = await _anime(db_session, -92100, (RelationType.Main, "Finished Airing"))
    done, c = await _anime(db_session, -92200, (RelationType.Main, "Finished Airing"))
    untouched, _ = await _anime(db_session, -92300, (RelationType.Main, "Finished Airing"))
    _rate(db_session, user, d[0], WatchStatus.dropped)
    _rate(db_session, user, c[0])
    await db_session.flush()
    library = await rating_service.rated_states_by_anime_id(db_session, user.id)
    for anime in (dropped, done, untouched):
        assert await rating_service.rated_state_of(db_session, user.id, anime.id) == library.get(anime.id)
    dao = rating_service.rating_dao
    whole = {r.anime_id: r.top_percent for r in await dao.get_anime_coverage(db_session, user.id)}
    assert [r.top_percent for r in await dao.get_anime_coverage(db_session, user.id, done.id)] == [whole[done.id]]
