import logging

from sqlalchemy import distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.daos.genre_dao import GenreDAO
from app.daos.media_dao import MediaDAO
from app.daos.rating_dao import RatingDAO
from app.daos.recommendation_dao import RecommendationDAO
from app.daos.search_filters import (
    aired_by_id,
    anime_genre_majority_relation,
    announcements_by_id,
    ranked_by,
    release_season_by_id,
    season_filter,
    top_percents,
    weighted_mean_votes_expr,
)
from app.daos.studio_dao import StudioDAO
from app.models.media import (
    AGE_RATING_TIERS,
    SEASON_ORDER,
    Media,
    MediaType,
    RelationType,
)
from app.models.user_settings import NameLanguage
from app.schemas.genre_schema import GenreOut
from app.schemas.media_filter_schema import (
    CatalogueSearchFilters,
    RatedState,
    SortKey,
    SortValueFields,
    ViewType,
)

logger = logging.getLogger(__name__)

media_dao = MediaDAO()
genre_dao = GenreDAO()
rating_dao = RatingDAO()
recommendation_dao = RecommendationDAO()
studio_dao = StudioDAO()


async def sort_values(
    db: AsyncSession, sort: SortKey, query: str, ids: list[int], user_id: int, *, per_anime: bool,
    name_language: NameLanguage,
) -> dict[int, SortValueFields]:
    """Each of `ids`' value under the search's sort: docs/features/search.md#sorting."""
    ranked = ranked_by(sort, query)
    if not ids:
        return {}
    top = await top_percents(db, ids, per_anime=per_anime) if ranked == SortKey.TOP_RATED else {}
    season = await release_season_by_id(db, ids, per_anime=per_anime) if ranked == SortKey.RELEASE else {}
    aired = await aired_by_id(db, ids, per_anime=per_anime) if ranked == SortKey.AIRED else {}
    announced = await announcements_by_id(db, ids, per_anime=per_anime) if ranked == SortKey.ANNOUNCED else {}
    yours = (
        await rating_dao.your_rating_by_id(db, user_id, ids, per_anime=per_anime)
        if ranked == SortKey.YOUR_RATING else {}
    )
    reasons = (
        await recommendation_dao.reasons(db, user_id, ids, per_anime=per_anime, name_language=name_language)
        if ranked == SortKey.FOR_YOU else {}
    )

    def fields(id_: int) -> SortValueFields:
        at, kind = announced.get(id_, (None, None))
        finished_on, airing_now, aired_season = aired.get(id_, (None, None, None))
        return SortValueFields(
            score_top_percent=top.get(id_), sort_season=season.get(id_, aired_season),
            finished_on=finished_on, airing_now=airing_now,
            announced_at=at, announced_type=kind, your_rating=yours.get(id_),
            recommendation=reasons.get(id_),
        )

    return {id_: fields(id_) for id_ in ids}


def chronological_media_key(
    season_year: int | None,
    season_name: str | None,
    mal_id: int,
) -> tuple:
    """Project-wide chronological sort key for media within an anime.

    Shared by `spoiler_service` (frontier walk), `anime_search_service`
    (media table + timeline chart), and `media_search_service` (related-
    media carousel + 'you are here' marker). Keep call sites going
    through this helper — diverging keys make the three surfaces disagree
    on order, which reads as a bug to users."""
    return (
        season_year or 9999,
        SEASON_ORDER.get(season_name or "", 0),
        mal_id,
    )


def select_note_target_index(media_list: list[Media], *, latest: bool) -> int:
    """Index of the media a bulk note attaches to: the chronologically FIRST
    (`latest=False`) or LAST (`latest=True`) 'main' media, falling back to the first/last
    media overall when the selection has none. Ordered by `chronological_media_key`
    (intrinsic media order, not request/click order), so it's invariant to how the media
    were selected. Shared by bulk watchlist (first — "start here") + bulk rating (last —
    "my take on the latest season") so the two can't drift on how the target is picked.
    Passes the raw `anime_season_name` enum straight through (the str-enum hashes to its
    value), matching `anime_search_service`/`media_search_service`."""
    mains = [(i, m) for i, m in enumerate(media_list) if m.relation_type.value == "main"]
    pool = mains or list(enumerate(media_list))
    pick = max if latest else min
    return pick(
        pool,
        key=lambda im: chronological_media_key(
            im[1].anime_season_year, im[1].anime_season_name, im[1].mal_id
        ),
    )[0]


def personal_scope(
    filters: CatalogueSearchFilters,
    states: dict[int, RatedState],
    listed: set[int],
    include: set[int] | None = None,
    scored: set[int] | None = None,
    *,
    recommended: set[int],
) -> tuple[set[int] | None, set[int]]:
    """The `(include, exclude)` ids the caller's personal filters leave, at whichever
    grain `states` (the rated rows), `listed`, `recommended` (the rows the `recommended` filter keeps)
    and `scored` (the rows their own-score filters pass, None without one) are keyed by. `include` is a scope already in force —
    the spoiler frontier — and None means no restriction.

    States are a union: with `none` selected the unrated rows pass, so the rated rows
    in an unselected state are excluded; without it, the selected ones are the include.
    An include absorbs the exclude, so the caller has one list to send."""
    exclude: set[int] = set()
    if scored is not None:
        include = scored if include is None else include & scored
    if filters.rated:
        selected = {id_ for id_, state in states.items() if state in filters.rated}
        if RatedState.NONE in filters.rated:
            exclude |= states.keys() - selected
        else:
            include = selected if include is None else include & selected
    for wanted, ids in ((filters.watchlisted, listed), (filters.recommended, recommended)):
        if wanted is True:
            include = ids if include is None else include & ids
        elif wanted is False:
            exclude |= ids
    if include is None:
        return None, exclude
    return include - exclude, set()


async def own_scored_ids(
    db: AsyncSession, filters: CatalogueSearchFilters, user_id: int, *, per_anime: bool,
) -> set[int] | None:
    """The rows the caller's own-score filters pass, for `personal_scope`'s `scored`; None
    without one."""
    if not filters.own_score_set:
        return None
    return await rating_dao.get_ids_by_own_score(
        db, user_id, per_anime=per_anime,
        score_min=filters.your_score_min, score_max=filters.your_score_max, top_percent=filters.your_top_percent,
    )


def sort_seasons(seasons: list[str]) -> list[str]:
    def season_sort_key(item):
        parts = item.split()
        if len(parts) == 2:
            season, year = parts
            return (int(year), SEASON_ORDER.get(season, 99))
        return (9999, 99)  # Put unparseable items at the end

    return sorted(seasons, key=season_sort_key, reverse=True)


async def _get_anime_majority_genres(db: AsyncSession) -> list[str]:
    """Genres that pass the majority rule (>50% of media) for at least one anime —
    the anime-view genre dropdown.

    Projects `DISTINCT genre_name` from the SAME relation the search filter tests
    membership against (`search_filters.anime_genre_majority_relation`), which is
    what makes the dropdown's promise true: every genre offered here can actually
    pass the filter. Duplicating the threshold instead would let the two drift
    into offering genres that return nothing.
    """
    majority = anime_genre_majority_relation()
    stmt = (
        select(distinct(majority.c.genre_name))
        .order_by(majority.c.genre_name)
    )
    result = await db.execute(stmt)
    return [row[0] for row in result.all()]


async def _get_anime_aggregated_ranges(db: AsyncSession) -> dict:
    """Get min/max of aggregated values across all anime for filter slider ranges."""
    # Subquery: per-anime aggregates. scored_by uses the relation-weighted mean
    # (Main+Alt only) so the anime-view "scored by" slider max tracks the same
    # value the cards show and the HAVING filter evaluates (search_anime_aggregated).
    anime_agg = (
        select(
            Media.anime_id,
            func.sum(Media.episodes).label("total_episodes"),
            func.sum(Media.total_watch_time).label("total_watch_time"),
            weighted_mean_votes_expr().label("avg_scored_by"),
        )
        .group_by(Media.anime_id)
    ).subquery()

    stmt = select(
        func.min(anime_agg.c.total_episodes),
        func.max(anime_agg.c.total_episodes),
        func.min(anime_agg.c.total_watch_time),
        func.max(anime_agg.c.total_watch_time),
        func.max(anime_agg.c.avg_scored_by),
    )
    result = await db.execute(stmt)
    row = result.one()

    return {
        "episodes_min": row[0],
        "episodes_max": row[1],
        "total_watch_time_min": row[2],
        "total_watch_time_max": row[3],
        "scored_by_min": 0,
        "scored_by_max": int(row[4]) if row[4] is not None else None,
    }


async def _fetch_shared_filter_values(db: AsyncSession) -> dict:
    """Categorical filter values shared between media and anime views."""
    # Every option sorts in Python by an explicit key (rules/database.md).
    relation_types = sorted(
        await media_dao.get_unique_in_field(db, field_name="relation_type"),
        key=list(RelationType).index,
    )
    media_types = sorted(
        await media_dao.get_unique_in_field(db, field_name="media_type"),
        key=list(MediaType).index,
    )

    # By tier rather than declaration, the order a filter by minimum age reads in.
    age_ratings = await media_dao.get_unique_in_field(db, field_name="age_rating")
    age_rating_values = sorted((r for r in age_ratings if r is not None), key=AGE_RATING_TIERS.__getitem__)

    airing_status = sorted(await media_dao.get_unique_in_field(db, field_name="airing_status"), key=str.casefold)

    anime_seasons_tuple = await media_dao.get_unique_in_fields(db, field_names=["anime_season_name", "anime_season_year"])
    anime_seasons = sort_seasons([season_filter(name, year) for name, year in anime_seasons_tuple if name and year])

    studio_names = await studio_dao.get_distinct_used_studios(db)

    sources = await media_dao.get_unique_in_field(db, field_name="original_source")

    return {
        "relation_type": relation_types,
        "media_type": media_types,
        "age_rating": age_rating_values,
        "airing_status": airing_status,
        "anime_season": anime_seasons,
        "studio_name": studio_names,
        "original_source": sorted((s for s in sources if s is not None), key=str.casefold),
        "score_min": 0.0,
        "score_max": 10.0,
    }


async def fetch_genres(db: AsyncSession) -> list[GenreOut]:
    """All genres with their descriptions, for the frontend's genre-badge
    tooltip lookup. Small static set — fetched once and cached client-side."""
    rows = await genre_dao.get_name_descriptions(db)
    return [GenreOut(name=name, description=description) for name, description in rows]


async def fetch_filter_values(db: AsyncSession, view_type: ViewType = ViewType.MEDIA) -> dict:
    shared = await _fetch_shared_filter_values(db)

    if view_type == ViewType.ANIME:
        genre_names = await _get_anime_majority_genres(db)
        anime_ranges = await _get_anime_aggregated_ranges(db)
        filter_values = {
            **shared,
            "genre_name": genre_names,
            **anime_ranges,
            # Anime view has no per-episode duration filter
            "duration_per_episode_min": None,
            "duration_per_episode_max": None,
        }
    else:
        genre_names = await genre_dao.get_distinct_used_genres(db)
        scored_by_min, scored_by_max = 0, (await media_dao.get_min_max(db, "scored_by"))[1]
        episodes_min, episodes_max = await media_dao.get_min_max(db, "episodes")
        duration_min, duration_max = await media_dao.get_min_max(db, "duration_seconds")
        watch_time_min, watch_time_max = await media_dao.get_min_max(db, "total_watch_time")

        filter_values = {
            **shared,
            "genre_name": genre_names,
            "scored_by_min": scored_by_min,
            "scored_by_max": scored_by_max,
            "episodes_min": episodes_min,
            "episodes_max": episodes_max,
            "duration_per_episode_min": duration_min,
            "duration_per_episode_max": duration_max,
            "total_watch_time_min": watch_time_min,
            "total_watch_time_max": watch_time_max,
        }

    logger.debug("Filter values (view_type=%s):\n%s", view_type, filter_values)
    return filter_values
