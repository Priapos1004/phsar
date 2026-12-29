from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    REAL,
    Select,
    case,
    cast,
    delete,
    exists,
    func,
    insert,
    select,
    true,
    update,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Row
from sqlalchemy.exc import IntegrityError, NoResultFound
from sqlalchemy.ext.asyncio import AsyncSession

from app.daos.base_dao import BaseDAO
from app.daos.rating_dao import rating_of, your_rating_key
from app.daos.search_filters import (
    AWAITED_STORY,
    FINISHED_IN,
    FINISHED_ON,
    MAIN_STORY,
    SEASON_KEY,
    TIMELINE_KEY,
    anime_genre_majority_relation,
    anime_mal_figures,
    display_title,
    top_percent_ranking,
    utc_today,
)
from app.daos.watchlist_dao import franchise_signals
from app.exceptions import (
    CouldNotValidateCredentialsError,
    UserSettingsNotFoundError,
)
from app.models.anime import Anime
from app.models.galaxy import GalaxyGroup, GalaxyStar
from app.models.genre import Genre, GenreType
from app.models.media import (
    AIRING_STATUS_CURRENTLY_AIRING,
    AIRING_STATUS_NOT_YET_AIRED,
    MAIN_STORY_RELATIONS,
    Media,
)
from app.models.media_genre import MediaGenre
from app.models.media_relation_edges import MediaRelationEdges
from app.models.ratings import Ratings
from app.models.recommendation import (
    Recommendation,
    RecommendationExposure,
    RecommendationHot,
    RecommendationResume,
    RecommendationState,
    RecommendationVerdict,
)
from app.models.tag import Tag
from app.models.user_settings import NameLanguage, UserSettings
from app.models.user_settings_event import UserSettingsEvent
from app.models.users import Users
from app.models.watch_event import WatchEvent
from app.models.watchlist import Watchlist
from app.models.watchlist_event import WatchlistEvent
from app.schemas.media_filter_schema import SortKey
from app.services.recommender_compute import FAMILY, Line, MediaRow, StarRow, Tile

# A recommender genre set is the anime's genres and themes, the tags the app lists together.
_GENRE_KINDS = (GenreType.Genres, GenreType.Themes)
ROW = 25  # the Home row's length, the frontend's `ROW_SIZE`: the stretch the exposure log covers


def _recommended(user_id: int) -> tuple:
    """The user's Recommended outside the hot tier: the `recommended` filter, and by rank the Home
    row."""
    return (
        Recommendation.user_id == user_id, Recommendation.verdict == RecommendationVerdict.RECOMMENDED,
        Recommendation.held.is_(False),
    )


def _state(user_id: int) -> Select:
    return select(RecommendationState.inputs_key, RecommendationState.exposed).where(RecommendationState.user_id == user_id)


def _stored(line: Line) -> dict[str, Any]:
    """A line as `Recommendation.lines` holds it: flat, the shape `recommendation_schema.ReasonLine`
    reads once `named` has read its ids."""
    return {"concept": line.concept, "multiplier": line.multiplier, "timing": line.timing, **line.facts}


def named(
    line: dict[str, Any], lists: Mapping[int, str], groups: Mapping[int, str | None], anime: Mapping[int, tuple[UUID, str]],
) -> dict[str, Any]:
    """A stored line with its ids read into what `recommendation_schema.ReasonLine` shows, and its
    family (docs/features/recommender.md, "Verdicts, the hot tier and reasons"). An id gone since
    reads None."""
    line = dict(line, family=FAMILY[line["concept"]])
    if "list_id" in line:
        line["list_name"] = lists.get(line.pop("list_id"))
    if "sector_id" in line:
        line["sector"], line["region"] = groups.get(line.pop("sector_id")), groups.get(line.pop("region_id"))
    if "anime_id" in line:
        line["anime"], line["title"] = anime.get(line.pop("anime_id"), (None, None))
    return line


def recommendation_of(user_id: int, anime_id):
    """The join onto the caller's stored ranking from a row carrying `anime_id`: 0 or 1 match,
    so it never fans out — the shape `rating_dao.rating_of` has."""
    return (Recommendation.user_id == user_id) & (Recommendation.anime_id == anime_id)


def for_you_key(*, per_anime: bool) -> tuple:
    """The `for_you` sort's key over `recommendation_of`'s join, and the ties it breaks first:
    docs/features/search.md, "Personal filters and sort"."""
    if per_anime:
        return func.min(Recommendation.rank), ()
    ranked = Recommendation.rank.is_not(None)
    return Recommendation.rank, (case((ranked, TIMELINE_KEY)).asc().nulls_last(), case((ranked, Media.mal_id)).asc())


def personal_sort(
    stmt, sort: SortKey, user_id: int, *, per_anime: bool, ratings: bool = False,
) -> tuple[Any, Any, tuple]:
    """`stmt` joined onto the caller's own rows a personal sort orders by — and onto their
    ratings whenever `ratings` asks, as a notes search does — with the sort's key and the ties
    it breaks first (`sort_order`'s `personal` and `tiebreak`), per anime or per media; every
    other sort has no key."""
    if sort == SortKey.YOUR_RATING or ratings:
        stmt = stmt.outerjoin(Ratings, rating_of(user_id))
    if sort == SortKey.YOUR_RATING:
        return stmt, your_rating_key(per_anime=per_anime), ()
    if sort == SortKey.FOR_YOU:
        anime_id = Anime.id if per_anime else Media.anime_id
        return stmt.outerjoin(Recommendation, recommendation_of(user_id, anime_id)), *for_you_key(per_anime=per_anime)
    return stmt, None, ()


# `inputs`' columns the catalogue moves, the anime-id sums with a merge or a split: `recommender_service._key`.
CATALOGUE_INPUTS = ("ratings_anime", "log_anime", "watched_anime", "stars_n", "stars_newest")


def _changes(model, user_id: int, name: str):
    """One row of `inputs`' key: count, latest change and the sum of the rows' anime ids."""
    return select(
        func.count().label(f"{name}_n"), func.max(model.modified_at).label(f"{name}_at"),
        func.sum(Media.anime_id).label(f"{name}_anime"),
    ).join(Media, Media.id == model.media_id).where(model.user_id == user_id).subquery()


class RecommendationDAO(BaseDAO[RecommendationState]):
    def __init__(self):
        super().__init__(RecommendationState)

    async def catalogue(self, db: AsyncSession) -> tuple[list[StarRow], list[MediaRow]]:
        """Every star with what the app says of its anime — MAL score, votes and "Top N%" as the
        card shows them, the majority genres — and every media of a
        starred anime, as the plain rows `recommender_compute` reads. The vector arrives as
        `real[]`, which converts an order of magnitude faster than pgvector's text form,
        parsed in Python."""
        on_map = select(GalaxyStar.anime_id)
        figures = {anime_id: (score, votes) for anime_id, score, votes in (await db.execute(anime_mal_figures(on_map))).all()}
        majority = anime_genre_majority_relation()
        genres: dict[int, list[str]] = {}
        for anime_id, name in (await db.execute(
            select(majority.c.anime_id, majority.c.genre_name)
            .join(Genre, Genre.name == majority.c.genre_name)
            .where(Genre.genre_type.in_(_GENRE_KINDS), majority.c.anime_id.in_(on_map))
        )).all():
            genres.setdefault(anime_id, []).append(name)
        top = top_percent_ranking(per_anime=True)
        stars = [
            StarRow(
                anime_id, list(features), uncertainty, sector, region,
                *figures.get(anime_id, (None, None)),
                genres=tuple(genres.get(anime_id, ())),
                top_percent=top_percent,
            )
            for anime_id, features, uncertainty, sector, region, top_percent in (await db.execute(
                # A vector column reads through its text form, which the event loop parses; a real
                # array parses about ten times faster.
                select(
                    GalaxyStar.anime_id, cast(GalaxyStar.features, ARRAY(REAL)), GalaxyStar.uncertainty,
                    GalaxyStar.sector_id, GalaxyStar.region_id, top.c.top_percent,
                ).outerjoin(top, top.c.id == GalaxyStar.anime_id).order_by(GalaxyStar.anime_id)
            )).all()
        ]
        rows = (await db.execute(
            select(
                Media.id, Media.anime_id, Media.mal_id, Media.relation_type, Media.media_type,
                Media.episodes, Media.duration_seconds, Media.total_watch_time,
                Media.anime_season_year, Media.anime_season_name, SEASON_KEY.label("season_key"),
                Media.premiere_day.label("premiere_day"), Media.aired_to, FINISHED_ON.label("finished_on"),
                FINISHED_IN.label("finished_in"), Media.airing_status,
                AWAITED_STORY.label("awaited"),
            ).where(Media.anime_id.in_(on_map))
        )).all()
        media = [
            MediaRow(
                media_id=m.id, anime_id=m.anime_id, mal_id=m.mal_id,
                main=m.relation_type in MAIN_STORY_RELATIONS, media_type=m.media_type.value,
                episodes=m.episodes, duration_seconds=m.duration_seconds, total_watch_time=m.total_watch_time,
                season_year=m.anime_season_year,
                season_name=m.anime_season_name.value if m.anime_season_name else None,
                season_key=m.season_key, premiere_day=m.premiere_day, aired_to=m.aired_to, finished_on=m.finished_on,
                finished_in=m.finished_in,
                unaired=m.airing_status == AIRING_STATUS_NOT_YET_AIRED,
                airing=m.airing_status == AIRING_STATUS_CURRENTLY_AIRING,
                awaited=m.awaited,
            )
            for m in rows
        ]
        return stars, media

    async def catalogue_key(self, db: AsyncSession) -> tuple:
        """A fingerprint of the rows `catalogue` reads, each table's `modified_at` stamps summed; not
        `genre`'s, which only the startup seeder writes. An insert adds a stamp, a delete takes one
        away, an update, a merge's or a split's included, moves one to its transaction's start, and
        a restore brings back others. Summed rather than maxed, since a long transaction commits
        behind a shorter one's stamp. Over every media, not only a star's: "Top N%" ranks the whole
        catalogue."""
        return tuple((await db.execute(select(*(
            select(func.sum(func.extract("epoch", table.modified_at))).scalar_subquery()
            for table in (Media, MediaGenre, MediaRelationEdges, GalaxyStar)
        )))).one())

    async def franchise(self, db: AsyncSession, user_id: int) -> dict[int, tuple[bool, int | None]]:
        """`franchise_signals` for every starred anime, listed or not: the readiness verdict's
        franchise inputs, from the query the watchlist's own verdict reads."""
        signals = franchise_signals(select(GalaxyStar.anime_id), user_id)
        stmt = select(signals.c.anime_id, signals.c.franchise_airing, signals.c.franchise_upcoming_key)
        return {anime_id: (bool(airing), key) for anime_id, airing, key in (await db.execute(stmt)).all()}

    async def inputs(self, db: AsyncSession, user_id: int) -> Row:
        """Everything a user's ranking is computed from, short of the date and the model's own
        version: docs/features/recommender.md, "Serving". Carries the recommender settings
        by name: `history_start`, the media whose rating the user's own order starts at (one
        rating per media), and `recommend_hot`, the hot level."""
        ratings, log = _changes(Ratings, user_id, "ratings"), _changes(WatchlistEvent, user_id, "log")
        watched = _changes(WatchEvent, user_id, "watched")  # a rewatch moves only this
        stars = select(func.count().label("stars_n"), func.max(GalaxyStar.id).label("stars_newest")).subquery()
        # One-row aggregates beside the settings row: the join is deliberately on nothing.
        stmt = (
            select(
                *ratings.c, *log.c, *watched.c, *stars.c, Ratings.media_id.label("history_start"),
                UserSettings.recommend_hot,
            )
            .select_from(UserSettings).join(ratings, true()).join(log, true()).join(watched, true()).join(stars, true())
            .outerjoin(Ratings, Ratings.id == UserSettings.history_start_rating_id)
            .where(UserSettings.user_id == user_id)
        )
        try:
            return (await db.execute(stmt)).one()
        except NoResultFound:
            raise UserSettingsNotFoundError() from None

    async def stored(self, db: AsyncSession, user_id: int) -> Row | None:
        """The state row's `inputs_key` and `exposed`."""
        return (await db.execute(_state(user_id))).one_or_none()

    async def lock(self, db: AsyncSession, user_id: int) -> Row:
        """`stored`, read under a lock on the user's state row (created empty if missing), so two
        recomputes or two exposure logs for one user queue rather than race. Raises when the user is
        gone, as `UserDAO.lock` does."""
        try:
            await db.execute(
                pg_insert(RecommendationState).values(user_id=user_id, inputs_key="", uuid=func.gen_random_uuid())
                .on_conflict_do_nothing(index_elements=["user_id"])
            )
            return (await db.execute(_state(user_id).with_for_update())).one()
        except (IntegrityError, NoResultFound):
            # The account's deletion took the state row, or the user a new one would name.
            raise CouldNotValidateCredentialsError() from None

    async def replace(self, db: AsyncSession, user_id: int, tiles: list[Tile], key: str) -> None:
        """Store a new ranking whole, its row not yet logged."""
        await db.execute(delete(Recommendation).where(Recommendation.user_id == user_id))
        if tiles:
            # executemany: one statement per row would cost a round-trip each.
            await db.execute(insert(Recommendation), [
                {"user_id": user_id, "anime_id": t.anime_id, "rank": t.rank, "verdict": t.verdict, "held": t.held,
                 "hot": list(t.hot), "heading": t.heading, "lines": [_stored(line) for line in t.lines]}
                for t in tiles
            ])
        await db.execute(update(RecommendationState).where(RecommendationState.user_id == user_id).values(
            inputs_key=key, exposed=False,
        ))

    async def expose(self, db: AsyncSession, user_id: int, now: datetime) -> None:
        """Log the stored ranking's row as seen, against the row last logged: docs/features/recommender.md,
        "The exposure log"."""
        stretch = RecommendationExposure
        shown = {anime: (id_, best) for anime, id_, best in (await db.execute(
            select(stretch.anime_id, stretch.id, stretch.best_rank).where(stretch.user_id == user_id, stretch.open)
        )).tuples().all()}
        row = list(enumerate((await db.execute(
            select(Recommendation.anime_id, Recommendation.heading).where(*_recommended(user_id))
            .order_by(Recommendation.rank).limit(ROW)
        )).all(), start=1))
        in_row = {t.anime_id for _, t in row}
        if left := [id_ for anime, (id_, _) in shown.items() if anime not in in_row]:
            await db.execute(update(stretch).where(stretch.id.in_(left)).values(open=False))
        # Bulk updates by primary key: one statement for the row, not one per anime.
        if stays := [{"id": shown[t.anime_id][0], "best_rank": min(shown[t.anime_id][1], position), "last_seen_at": now}
                     for position, t in row if t.anime_id in shown]:
            await db.execute(update(stretch), stays)
        if entered := [{"user_id": user_id, "anime_id": t.anime_id, "best_rank": position, "concept": t.heading,
                        "created_at": now, "last_seen_at": now, "open": True}
                       for position, t in row if t.anime_id not in shown]:
            await db.execute(insert(stretch), entered)
        await db.execute(update(RecommendationState).where(RecommendationState.user_id == user_id).values(exposed=True))

    async def log_hot(
        self, db: AsyncSession, user_id: int, anime: Mapping[int, tuple[tuple[str, ...], date | None]], now: datetime,
    ) -> None:
        """Log the anime a stored ranking read hot, each with its reasons and finale, against the
        stretches open: docs/features/recommender.md, "The hot log"."""
        stretch = RecommendationHot
        open_ = {a: (id_, (tuple(reasons), finale)) for a, id_, reasons, finale in (await db.execute(
            select(stretch.anime_id, stretch.id, stretch.reasons, stretch.finale)
            .where(stretch.user_id == user_id, stretch.closed_at.is_(None))
        )).tuples().all()}
        kept = {a for a, (_, facts) in open_.items() if anime.get(a) == facts}
        # Closed before the new ones open, so the unique open index never holds two.
        if ended := [id_ for a, (id_, _) in open_.items() if a not in kept]:
            await db.execute(update(stretch).where(stretch.id.in_(ended)).values(closed_at=now))
        if new := [{"user_id": user_id, "anime_id": a, "created_at": now, "reasons": list(reasons), "finale": finale}
                   for a, (reasons, finale) in anime.items() if a not in kept]:
            await db.execute(insert(stretch), new)

    async def hot_log(self, db: AsyncSession, user_id: int) -> Sequence[Row]:
        """The user's hot log: `anime_id`, `created_at`, `closed_at`, `reasons`, `finale`."""
        stretch = RecommendationHot
        return (await db.execute(
            select(stretch.anime_id, stretch.created_at, stretch.closed_at, stretch.reasons, stretch.finale)
            .where(stretch.user_id == user_id)
        )).all()

    async def ranking(self, db: AsyncSession, user_id: int) -> list[tuple[int, str, bool]]:
        """The stored ranking in order: anime id, verdict, held."""
        rows = await db.execute(
            select(Recommendation.anime_id, Recommendation.verdict, Recommendation.held)
            .where(Recommendation.user_id == user_id).order_by(Recommendation.rank)
        )
        return list(rows.tuples())

    async def hot_setting(self, db: AsyncSession, user_id: int) -> Sequence[Row]:
        """The user's `recommend_hot` over time, `(at, value)` in order: the settings' history."""
        event = UserSettingsEvent
        return (await db.execute(
            select(event.at, event.value).where(event.user_id == user_id, event.setting == "recommend_hot")
            .order_by(event.at, event.id)
        )).all()

    async def stretches(self, db: AsyncSession, user_id: int) -> Sequence[Row]:
        """The user's exposure log: `anime_id`, `best_rank`, `concept`, `created_at`, `last_seen_at`."""
        stretch = RecommendationExposure
        return (await db.execute(
            select(stretch.anime_id, stretch.best_rank, stretch.concept, stretch.created_at, stretch.last_seen_at)
            .where(stretch.user_id == user_id)
        )).all()

    async def ranked_users(self, db: AsyncSession) -> Sequence[Row]:
        """Every user with a stored ranking: `id`, `uuid`."""
        return (await db.execute(
            select(Users.id, Users.uuid).join(RecommendationState, RecommendationState.user_id == Users.id)
            .order_by(Users.id)
        )).all()

    async def kept(self, db: AsyncSession, user_id: int) -> bytes | None:
        return await db.scalar(select(RecommendationResume.state).where(RecommendationResume.user_id == user_id))

    async def keep(self, db: AsyncSession, user_id: int, state: bytes) -> None:
        stmt = pg_insert(RecommendationResume).values(user_id=user_id, state=state, uuid=func.gen_random_uuid())
        await db.execute(stmt.on_conflict_do_update(
            index_elements=["user_id"], set_={"state": stmt.excluded.state, "modified_at": func.now()},
        ))

    async def recommended_ids(self, db: AsyncSession, user_id: int, *, per_anime: bool) -> set[int]:
        """The caller's Recommended anime outside the hot tier or, per media, their media."""
        recommended = select(Recommendation.anime_id).where(*_recommended(user_id))
        if not per_anime:
            recommended = select(Media.id).where(Media.anime_id.in_(recommended))
        return set((await db.execute(recommended)).scalars())

    async def reasons(
        self, db: AsyncSession, user_id: int, ids: list[int], *, per_anime: bool, name_language: NameLanguage,
    ) -> dict[int, dict[str, Any]]:
        """Each of `ids`' stored verdict and reasons, as `recommendation_schema.RecommendationOut`
        reads them, each line's ids `named` in the caller's title language."""
        owner = Recommendation.anime_id if per_anime else Media.id
        stmt = (
            select(owner, Recommendation.verdict, Recommendation.held, Recommendation.hot, Recommendation.lines)
            .where(Recommendation.user_id == user_id)
        )
        if not per_anime:
            stmt = stmt.join(Media, Media.anime_id == Recommendation.anime_id)
        rows = (await db.execute(stmt.where(owner.in_(ids)))).tuples().all()
        stored_lines = [line for *_, lines in rows for line in lines]

        def ids_named(*keys: str) -> set[int]:
            return {line[k] for line in stored_lines for k in keys if line.get(k) is not None}

        # Each lookup runs only when the page holds such an id: a round trip for nothing otherwise.
        list_ids, group_ids, anime_ids = ids_named("list_id"), ids_named("sector_id", "region_id"), ids_named("anime_id")
        lists = dict((await db.execute(
            select(Tag.id, Tag.name).where(Tag.user_id == user_id, Tag.id.in_(list_ids))
        )).tuples().all()) if list_ids else {}
        groups = dict((await db.execute(
            select(GalaxyGroup.id, func.coalesce(GalaxyGroup.name, GalaxyGroup.auto_name)).where(GalaxyGroup.id.in_(group_ids))
        )).tuples().all()) if group_ids else {}
        anime = {
            id_: (uuid, title) for id_, uuid, title in (await db.execute(
                select(Anime.id, Anime.uuid, display_title(Anime, name_language)).where(Anime.id.in_(anime_ids))
            )).tuples().all()
        } if anime_ids else {}
        return {
            id_: {"verdict": verdict, "held": held, "hot": hot, "lines": [named(line, lists, groups, anime) for line in lines]}
            for id_, verdict, held, hot, lines in rows
        }

    async def standing(self, db: AsyncSession, user_id: int, anime_uuid: UUID) -> Row | None:
        """What decides whether an anime can be a candidate before its ratings do: `anime_id`,
        `on_map`, `aired_main` (a main-story media aired, by `recommender_compute.Catalogue.aired_day`'s
        rule) and `listed` (any of its media on the user's watchlist). None when no anime has the
        uuid."""
        of_anime = Media.anime_id == Anime.id
        aired = Media.is_rateable & func.coalesce(Media.premiere_day <= utc_today(), true())
        stmt = select(
            Anime.id.label("anime_id"),
            exists().where(GalaxyStar.anime_id == Anime.id).label("on_map"),
            exists().where(of_anime, aired, MAIN_STORY).label("aired_main"),
            exists().where(of_anime, Watchlist.media_id == Media.id, Watchlist.user_id == user_id).label("listed"),
        ).where(Anime.uuid == anime_uuid)
        return (await db.execute(stmt)).one_or_none()

    async def watchlist_events(self, db: AsyncSession, user_id: int) -> list[Row]:
        """The user's watchlist history in order, each event with its list's id."""
        stmt = (
            select(WatchlistEvent.media_id, WatchlistEvent.kind, WatchlistEvent.priority, WatchlistEvent.tag_id.label("tag"), WatchlistEvent.at)
            .where(WatchlistEvent.user_id == user_id)
            .order_by(WatchlistEvent.at, WatchlistEvent.id)
        )
        return list((await db.execute(stmt)).all())

    async def log_start(self, db: AsyncSession) -> datetime | None:
        """When the watchlist's log began: its history is whole from here on."""
        # Its first row is a seed row, logged with every other: the primary key finds it.
        return await db.scalar(select(WatchlistEvent.created_at).order_by(WatchlistEvent.id).limit(1))
